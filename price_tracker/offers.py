"""Normalize vendor identifiers before consulting historical matches."""
import re
from urllib.parse import quote, urlsplit, urlunsplit

from cigars.models import Cigar

from .matcher import _basic_normalize


def prepare_offer(source, item):
    raw = item.raw_data
    title = raw.get('title') or raw.get('title_original') or raw.get('coh_name') or item.name
    if source.slug == 'hyhpuro' and ('品鉴装' in title or '组合包' in title or '&' in item.name):
        return False
    if '品鉴包' in title or re.search(r'\b(?:sampler|assortment)\b', title, re.I):
        return False
    if source.slug in {'coh', 'coh_china'}:
        product = raw.get('coh_name') or raw.get('product') or item.name
        if raw.get('brand') == 'Combinaciones' or product.count(',') >= 2 or title.count(',') >= 2:
            return False
    item.url = canonical_url(source.slug, item.url, raw, item.name)
    return True


def canonical_url(slug, url, raw, name=''):
    if not url:
        return ''
    raw = raw if isinstance(raw, dict) else {}
    if slug in {'coh', 'coh_china'} and '/cigars-' in url:
        # A COH URL addresses the entire brand, including several packages.
        product = raw.get('coh_name') or raw.get('product') or name
        if product:
            label = ' '.join(f"{product} {raw.get('box_info') or ''}".lower().split())
            return url.split('#')[0] + '#' + quote(label, safe='')
    if slug == 'lcdh_dl':
        parts = urlsplit(url)
        path = re.sub(r'^/[a-z]{2}_[A-Z]{2}/shop/', '/shop/', parts.path)
        if re.match(r'^/shop/\d+-', path):
            return urlunsplit((parts.scheme, parts.netloc, path, '', ''))
    return url


def offer_urls(snapshots):
    # Shopify previously stored a product URL without a variant ID.
    # Merge legacy history only when the package identifies one variant.
    urls, variants, legacy = {}, {}, {}
    for snap in snapshots:
        url = canonical_url(snap.source.slug, snap.url, snap.raw_data)
        urls[snap.id] = url
        if snap.source.slug != 'lcdh_brussels':
            continue
        base, marker, _ = url.partition('?variant=')
        key = (snap.cigar_id, snap.source_id, snap.box_size, base)
        if marker:
            variants.setdefault(key, set()).add(url)
        else:
            legacy[snap.id] = key
    for pk, key in legacy.items():
        choices = variants.get(key, set())
        if len(choices) == 1:
            urls[pk] = next(iter(choices))
    return urls

def _current_cigar(brand, name):
    matches = list(Cigar.objects.filter(brand__iexact=brand, english_name__iexact=name,
                                        status='Current')[:2])
    return matches[0] if len(matches) == 1 else None


def match_offer(source, item, cache, matcher):
    raw = item.raw_data
    if source.slug == 'hyhpuro':
        name = re.sub(r'\s+\d+s$', '', item.name, flags=re.I)
        key = _basic_normalize(name)
        aliases = {
            'romeoyjulietano1': ('Romeo y Julieta', 'Romeo No.1'),
            'romeoyjulietano2': ('Romeo y Julieta', 'Romeo No.2'),
            'romeoyjulietano3': ('Romeo y Julieta', 'Romeo No.3'),
            'romeoyjulietachurchils': ('Romeo y Julieta', 'Churchills'),
            'hupmannno2': ('H. Upmann', 'Upmann No.2'),
            'punchpunch': ('Punch', 'Punch Punch'),
            'diplomaticosn2': ('Diplomáticos', 'Diplomáticos No.2'),
            'partagasshort': ('Partagás', 'Shorts'),
            'cohibabhkbehike52': ('Cohiba', 'BHK 52'),
        }
        if key in aliases:
            brand, target = aliases[key]
            if _basic_normalize(raw.get('brand')) != _basic_normalize(brand):
                return None
            return _current_cigar(brand, target)
    if source.slug == 'lcdh_dl' and re.search(r'\bcigarillos?\b', raw.get('title_original', ''), re.I):
        brand = raw.get('brand') or ''
        product = re.sub('^' + re.escape(brand) + r'\s+', '', item.name, flags=re.I)
        if _basic_normalize(brand) in {'cohiba', 'trinidad'} and product.lower() == 'shorts':
            product = 'Short'
        # Never fuzzy-match a machine-made cigarillo to a premium cigar.
        if not brand or not product:
            return None
        if _basic_normalize(brand) == 'partagas':
            brand = 'Partagás'
        candidates = Cigar.objects.filter(brand__iexact=brand, status='Current',
                                           english_name__istartswith=product)
        exact = [c for c in candidates if re.split(r'\s+[\u4e00-\u9fff]', c.english_name)[0].casefold()
                 == product.casefold()]
        return exact[0] if len(exact) == 1 else None
    if source.slug in {'coh', 'coh_china'} and _basic_normalize(raw.get('brand', '')) == 'montecristo':
        product = _basic_normalize(raw.get('coh_name') or raw.get('product') or item.name).removeprefix('montecristo')
        intended = {
            'especialno2': 'Montecristo Especiales No.2',
            'especialesno2': 'Montecristo Especiales No.2',
            'petitedmundosa/t': 'Petit Edmundo',
            'petitedmundoa/t': 'Petit Edmundo',
            'petittubos': 'Petit Tubos',
            'no2': 'Montecristo No.2',
        }.get(product)
        if intended:
            return Cigar.objects.filter(brand__iexact='Montecristo', english_name__iexact=intended).first()
    return cache.get(item) or matcher.match_cigar(item)
