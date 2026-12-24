import json
import re

from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.shortcuts import render, redirect
from django.http import Http404
from django.views.generic import RedirectView, TemplateView
from urllib.parse import urlencode, urlsplit

from cigars import views
from cigars import agent_api
from cigars import sales_api
from cigars import accessories
from cigars import inventory_api, product_pricing
from cigars.auth_views import api_login, api_logout, api_me
from cigars.guide_views import guide_status, guide_complete, guide_replay
from privnote.access import access_notes, access_detail, access_event
from privnote.views import (
    api_privnote, create as privnote_create,
    payment_submission as privnote_payment_submission,
    payment_image as privnote_payment_image,
    search_cigars as privnote_search_cigars,
    list_payment_methods as privnote_payment_methods,
    payment_method_action as privnote_payment_method_action,
    list_payment_orders as privnote_payment_orders,
    search_customers as privnote_search_customers,
    list_quote_products as privnote_quote_products,
    upload_image as privnote_upload_image,
)


SITE_DESCRIPTIONS = json.loads(
    (settings.BASE_DIR / 'frontend' / 'seo-descriptions.json').read_text(encoding='utf-8')
)
LOGIN_PAGE_COPY = json.loads(
    (settings.BASE_DIR / 'frontend' / 'login-page.json').read_text(encoding='utf-8')
)

# Keep these page routes aligned with frontend/src/App.tsx and businessRoutes.ts.
# A namespace prefix is insufficient: unknown children otherwise become soft 404s.
SPA_PAGE_PATHS = frozenset({
    '/library', '/library/brand',
    '/inventory', '/inventory/purchases',
    '/sales', '/sales/receipts', '/sales/customers',
    '/accounting', '/accounting/day1',
    '/accounting/reports/monthly', '/accounting/reports/contributions',
    '/reports/monthly', '/reports/contributions',
    '/help', '/prices', '/prices/manage', '/prices/alerts', '/privnote', '/login',
})
SPA_PARAMETER_PATH = re.compile(r'/(?:prices/cigar/[0-9]+(?:/[^/]+)?|p/[^/]+)')
LIBRARY_PATH = re.compile(r'/library(?:/brand/[^/]+|/cigar/[0-9]+(?:/[^/]+)?)?')
STAFF_PAGE_PREFIXES = (
    '/library', '/inventory', '/sales', '/accounting', '/reports',
    '/help', '/prices', '/privnote',
)


def is_staff_page_path(path):
    normalized = path.removesuffix('/') or '/'
    return any(normalized == prefix or normalized.startswith(prefix + '/')
               for prefix in STAFF_PAGE_PREFIXES)


def admin_login_redirect(request):
    if request.user.is_authenticated:
        if request.user.is_staff:
            return redirect('/admin/')
        return redirect('/')
    next_url = request.GET.get('next', '/admin/')
    # 防止循环：next 指向 /admin/login/ 时纠正为 /admin/
    if next_url.startswith('/admin/login'):
        next_url = '/admin/'
    return redirect(f'/login/?{urlencode({"next": next_url})}')


def spa_index(request):
    """Catch-all SPA entry point"""
    if settings.STOREFRONT_ENABLED:
        from storefront.views import page
        public_path = request.path in ('/', '/catalog', '/catalog/') or request.path.startswith(('/ru', '/en', '/brand/', '/cigar/'))
        if public_path:
            return page(request)
        # Unknown URLs must not become indexable 200 responses with an empty SPA.
        spa_path = request.path.removesuffix('/')
        staff_or_existing = (
            spa_path in SPA_PAGE_PATHS
            or SPA_PARAMETER_PATH.fullmatch(spa_path)
            or LIBRARY_PATH.fullmatch(spa_path)
        )
        if not staff_or_existing:
            raise Http404
    if is_staff_page_path(request.path):
        if not request.user.is_authenticated:
            return private_page_response(redirect(f'/login/?{urlencode({"next": request.get_full_path()})}'))
        if not request.user.is_staff:
            return private_page_response(redirect('/'))
    dev_host = urlsplit(request.build_absolute_uri()).hostname or 'localhost'
    if ':' in dev_host:
        dev_host = f'[{dev_host}]'
    is_login = request.path.rstrip('/') == '/login'
    response = render(request, 'spa_index.html', {
        'debug': settings.DEBUG,
        'vite_origin': f'{request.scheme}://{dev_host}:5173',
        'app_runtime_config': {
            'storefrontEnabled': settings.STOREFRONT_ENABLED,
            'djangoOrigin': request.build_absolute_uri('/').rstrip('/'),
        },
        # The current page content is Chinese; translations are reserved for localized pages.
        'page_title': LOGIN_PAGE_COPY['title'] if is_login else 'CigarDomTabaka',
        'site_description': LOGIN_PAGE_COPY['description'] if is_login else SITE_DESCRIPTIONS['zh-CN'],
    })
    if (is_staff_page_path(request.path) or request.path.rstrip('/') == '/login'
            or request.path.startswith('/p/')):
        return private_page_response(response)
    return response


def private_page_response(response):
    response['X-Robots-Tag'] = 'noindex, nofollow'
    response['Cache-Control'] = 'no-store'
    return response


def robots(request):
    return render(request, 'robots.txt', {
        'storefront_sitemap': settings.STOREFRONT_ORIGIN.rstrip('/') + '/sitemap-storefront.xml' if settings.STOREFRONT_ENABLED else '',
    }, content_type='text/plain; charset=utf-8')


urlpatterns = [
    path('robots.txt', robots, name='robots'),
    path('', include('storefront.urls')),
    path('yandex_b944c5e69a8995a8.html', TemplateView.as_view(
        template_name='yandex_b944c5e69a8995a8.html',
    ), name='yandex_verification'),
    # Resolve conventional icon URLs before the SPA catch-all.
    path('favicon.ico', RedirectView.as_view(
        url=f'{settings.STATIC_URL}frontend/favicon.ico', permanent=True,
    )),
    path('favicon.svg', RedirectView.as_view(
        url=f'{settings.STATIC_URL}frontend/favicon.svg', permanent=True,
    )),
    path('admin/login/', admin_login_redirect),
    path('admin/', admin.site.urls),
    # API endpoints
    path('api/login/', api_login, name='api_login'),
    path('api/logout/', api_logout, name='api_logout'),
    path('api/auth/me/', api_me, name='api_auth_me'),
    path('api/guides/status/', guide_status, name='guide_status'),
    path('api/guides/complete/', guide_complete, name='guide_complete'),
    path('api/guides/replay/', guide_replay, name='guide_replay'),
    path('api/brands/', views.api_brand_list, name='api_brand_list'),
    path('api/brands/<slug:slug>/', views.api_brand_detail, name='api_brand_detail'),
    path('api/cigars/<int:cigar_id>/', views.api_cigar_detail, name='api_cigar_detail'),
    path('api/product-prices/', product_pricing.product_prices, name='product_prices'),
    path('api/accessories/', accessories.catalog),
    path('api/accessories/<int:pk>/', accessories.catalog),
    path('api/inventory/', views.api_inventory, name='api_inventory'),
    path('api/agent/search/', agent_api.search_inventory, name='agent_search_inventory'),
    path('api/agent/stock/', agent_api.stock_query, name='agent_stock_query'),
    path('api/agent/suppliers/', agent_api.supplier_list, name='agent_supplier_list'),
    path('api/agent/purchase-orders/create/', agent_api.create_purchase_order_command, name='agent_create_purchase_order'),
    path('api/agent/purchase-orders/update/', agent_api.update_purchase_order_command, name='agent_update_purchase_order'),
    path('api/agent/purchase-orders/cancel/', agent_api.cancel_purchase_order_command, name='agent_cancel_purchase_order'),
    path('api/agent/purchase-orders/receive/', agent_api.receive_purchase_order_command, name='agent_receive_purchase_order'),
    path('api/agent/purchase-orders/reverse-receive/', agent_api.reverse_purchase_receipt_command, name='agent_reverse_purchase_receipt'),
    path('api/agent/orders/', agent_api.sales_orders_query, name='agent_sales_orders'),
    path('api/agent/orders/<int:order_id>/', agent_api.sales_order_detail_query, name='agent_sales_order_detail'),
    path('api/agent/orders/create/', agent_api.create_sales_order_command, name='agent_create_sales_order'),
    path('api/agent/orders/update/', agent_api.update_sales_order_command, name='agent_update_sales_order'),
    path('api/agent/orders/confirm/', agent_api.confirm_sales_order_command, name='agent_confirm_sales_order'),
    path('api/agent/orders/cancel/', agent_api.cancel_sales_order_command, name='agent_cancel_sales_order'),
    path('api/agent/orders/ship/', agent_api.ship_sales_order_command, name='agent_ship_sales_order'),
    path('api/agent/orders/prepare-preorder/', agent_api.prepare_sales_preorder_command, name='agent_prepare_sales_preorder'),
    path('api/agent/orders/receive/', agent_api.receive_sales_order_payment_command, name='agent_receive_sales_order_payment'),
    path('api/agent/orders/refund/', agent_api.refund_sales_order_payment_command, name='agent_refund_sales_order_payment'),
    path('api/agent/orders/return/', agent_api.return_sales_order_command, name='agent_return_sales_order'),
    path('api/agent/orders/transport-cost/', agent_api.record_sales_transport_cost_command, name='agent_record_sales_transport_cost'),
    path('api/agent/stock/adjust/', agent_api.adjust_stock_command, name='agent_adjust_stock'),
    path('api/agent/stock/adjust/reverse/', agent_api.reverse_stock_adjustment_command, name='agent_reverse_stock_adjustment'),
    path('api/agent/stock/audit/', agent_api.inventory_audit_query, name='agent_inventory_audit'),
    path('api/agent/reports/basic/', agent_api.business_report, name='agent_business_report'),
    path('api/sales/orders/', sales_api.sales_orders, name='sales_orders'),
    path('api/sales/orders/<int:order_id>/', sales_api.sales_order_detail, name='sales_order_detail'),
    path('api/sales/orders/<int:order_id>/confirm/', sales_api.sales_order_confirm, name='sales_order_confirm'),
    path('api/sales/orders/<int:order_id>/prices/', sales_api.sales_order_prices, name='sales_order_prices'),
    path('api/sales/orders/<int:order_id>/items/', sales_api.sales_order_items, name='sales_order_items'),
    path('api/sales/orders/<int:order_id>/cancel/', sales_api.sales_order_cancel, name='sales_order_cancel'),
    path('api/sales/orders/<int:order_id>/adjust-remainder/', sales_api.sales_adjust_remainder),
    path('api/sales/orders/<int:order_id>/refund-difference/', sales_api.sales_refund_difference),
    path('api/sales/orders/<int:order_id>/customer-charge/', sales_api.sales_order_charge),
    path('api/sales/orders/<int:order_id>/shipping-address/', sales_api.sales_order_shipping_address),
    path('api/sales/orders/<int:order_id>/dispatch/', sales_api.sales_order_dispatch),
    path('api/sales/orders/<int:order_id>/dispatch-cost/', sales_api.sales_dispatch_cost),
    path('api/sales/orders/<int:order_id>/ship/', sales_api.sales_order_ship, name='sales_order_ship'),
    path('api/sales/orders/<int:order_id>/prepare-preorder/', sales_api.sales_order_prepare_preorder, name='sales_order_prepare_preorder'),
    path('api/sales/preorder-sources/<int:purchase_id>/', sales_api.sales_preorder_source, name='sales_preorder_source'),
    path('api/sales/orders/<int:order_id>/receive/', sales_api.sales_order_receive, name='sales_order_receive'),
    path('api/sales/orders/<int:order_id>/withdraw-receipt/', sales_api.sales_order_withdraw_receipt, name='sales_order_withdraw_receipt'),
    path('api/sales/orders/<int:order_id>/payment-submissions/', sales_api.sales_order_payment_submissions, name='sales_order_payment_submissions'),
    path('api/sales/orders/<int:order_id>/payment-submissions/<int:submission_id>/accept/', sales_api.sales_order_payment_submission_accept, name='sales_order_payment_submission_accept'),
    path('api/sales/orders/<int:order_id>/payment-submissions/<int:submission_id>/needs-more/', sales_api.sales_order_payment_submission_needs_more, name='sales_order_payment_submission_needs_more'),
    path('api/sales/orders/<int:order_id>/payment-submissions/<int:submission_id>/attachments/<int:attachment_id>/', sales_api.sales_order_payment_attachment, name='sales_order_payment_attachment'),
    path('api/sales/orders/<int:order_id>/refund/', sales_api.sales_order_refund, name='sales_order_refund'),
    path('api/sales/orders/<int:order_id>/return/', sales_api.sales_order_return, name='sales_order_return'),
    path('api/sales/orders/<int:order_id>/transport-cost/', sales_api.sales_order_transport_cost, name='sales_order_transport_cost'),
    path('api/sales/customers/', sales_api.sales_customers, name='sales_customers'),
    path('api/sales/customers/<int:customer_id>/', sales_api.sales_customer_detail, name='sales_customer_detail'),
    path('api/sales/customers/<int:customer_id>/addresses/', sales_api.sales_customer_addresses),
    path('api/sales/customers/<int:customer_id>/addresses/<int:address_id>/', sales_api.sales_customer_addresses),
    path('api/inventory/adjustments/<int:adjustment_id>/reverse/', inventory_api.inventory_adjustment_reverse, name='inventory_adjustment_reverse'),
    path('api/inventory/audit/', inventory_api.inventory_audit, name='inventory_audit'),
    path('api/inventory/suppliers/', inventory_api.inventory_suppliers, name='inventory_suppliers'),
    path('api/inventory/purchases/', inventory_api.inventory_purchases, name='inventory_purchases'),
    path('api/inventory/purchases/<int:purchase_id>/', inventory_api.inventory_purchases, name='inventory_purchase_detail'),
    path('api/accounting/', include('accounting.urls')),
    path('api/prices/', include('price_tracker.urls')),
    # Privnote — JSON API + customer view API (frontend handled by React SPA)
    path('api/privnote/<str:token>/', api_privnote, name='api_privnote'),
    path('api/privnote/<str:token>/events/', access_event, name='privnote_access_event'),
    path('privnote/api/access/', access_notes, name='privnote_access_notes'),
    path('privnote/api/access/<str:token>/', access_detail, name='privnote_access_detail'),
    path('api/privnote/<str:token>/payment-submissions/', privnote_payment_submission, name='privnote_payment_submission'),
    path('api/privnote/<str:token>/payment-images/<str:image_id>/', privnote_payment_image, name='privnote_payment_image'),
    path('privnote/create/', privnote_create, name='privnote_create'),
    path('privnote/api/search-cigars/', privnote_search_cigars, name='privnote_search_cigars'),
    path('privnote/api/payment-methods/', privnote_payment_methods, name='privnote_payment_methods'),
    path('privnote/api/payment-methods/<int:method_id>/<str:action>/', privnote_payment_method_action, name='privnote_payment_method_action'),
    path('privnote/api/payment-orders/', privnote_payment_orders, name='privnote_payment_orders'),
    path('privnote/api/search-customers/', privnote_search_customers, name='privnote_search_customers'),
    path('privnote/api/quote-products/', privnote_quote_products, name='privnote_quote_products'),
    path('privnote/api/upload-image/', privnote_upload_image, name='privnote_upload_image'),
    # SPA catch-all (must be last)
    re_path(r'^(?!admin/|api(?:/|$)|privnote/api(?:/|$)|static/|media/).*$', spa_index, name='spa_index'),
]

# Serve a React-rendered localized error artifact while preserving Django's
# real 404 status. API namespace misses stay JSON through the same handler.
handler404 = 'cigardomtabaka_backend.error_views.not_found'

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
