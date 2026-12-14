import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import '../../styles/globals.css';
import { SiteHeader, StaffDock } from '../../components/site/SiteHeader';
import { SiteFooter } from '../../components/site/SiteFooter';
import Breadcrumb from '../../components/layout/Breadcrumb';
import { PageMetaContext } from '../../contexts/pageMetaStore';
import PricingPreview from './PricingPreview';

// 复用正式员工端外壳。试用入口不读取登录态，不向业务接口发送请求。
const user = { username: '试用账号', is_staff: true, is_superuser: false };
const pathname = '/prices/manage';
const meta = { title: '商品定价', breadcrumbs: [{ label: '首页' }, { label: '价格' }, { label: '商品定价' }] };

function previewOnly() {
  window.alert('当前是独立试用页，未连接正式站点。');
}

createRoot(document.getElementById('root')!).render(
  <MemoryRouter initialEntries={[pathname]}>
    <div className="min-h-screen flex flex-col bg-cream" onClick={event => {
      if ((event.target as Element).closest('a')) {
        event.preventDefault();
        previewOnly();
      }
    }} onSubmitCapture={event => {
      if ((event.target as Element).closest('.site-search')) {
        event.preventDefault();
        previewOnly();
      }
    }}>
      <SiteHeader user={user} pathname={pathname} onLogout={previewOnly} />
      <main className="flex-1">
        <div className="max-w-[1480px] mx-auto px-4 sm:px-6 pt-2 pb-6">
          <div className="flex items-baseline justify-between">
            <PageMetaContext.Provider value={{ meta, setMeta: () => {} }}><Breadcrumb /></PageMetaContext.Provider>
            <span className="text-[11px] text-muted sm:hidden">示例 · 刷新重置</span>
          </div>
          <PricingPreview />
        </div>
      </main>
      <SiteFooter site={{ map_url: '#' }} />
      <StaffDock user={user} pathname={pathname} />
    </div>
  </MemoryRouter>,
);
