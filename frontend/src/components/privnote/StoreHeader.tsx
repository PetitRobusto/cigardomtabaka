import { MapPin, Phone, MessageCircle } from "lucide-react";
import { brandDockLogoUrl, brandLogoUrl } from "../../utils/brandAssets";

export default function StoreHeader({ compact = false, inline = false }: { compact?: boolean; inline?: boolean }) {
  if (inline) {
    return (
      <div className="flex items-center gap-2 font-display text-base font-semibold">
        <img src={brandLogoUrl} alt="CigarDomTabaka" width={32} height={32} className="h-8 w-8 object-contain" />
        莫斯科烟草之家
      </div>
    );
  }

  return (
    <div className="bg-accent-light border border-accent/20 rounded-sm px-5 py-5 mb-6 text-center">
      <div className="mb-3 flex items-center justify-center gap-3">
        <img
          src={compact ? brandDockLogoUrl : brandLogoUrl}
          alt="CigarDomTabaka"
          width={compact ? 80 : 120}
          height={compact ? 66 : 120}
          className={`${compact ? "h-auto w-20" : "h-24 w-24 sm:h-[120px] sm:w-[120px]"} object-contain`}
        />
      </div>
      <h2 className="text-lg font-bold tracking-wide text-fg mb-2">
        莫斯科烟草之家
        <br />
        <span className="font-normal text-sm text-muted">
          Москва Сигар дом табака
        </span>
      </h2>
      <div className="flex flex-wrap gap-x-5 gap-y-1.5 text-xs text-muted justify-center">
        <span className="flex items-center gap-1">
          <MapPin className="w-3.5 h-3.5 text-accent" />
          Москва, Молодёжная ул. 3
        </span>
        <span className="flex items-center gap-1">
          <Phone className="w-3.5 h-3.5 text-accent" />
          +7 929 638-48-78
        </span>
        <span className="flex items-center gap-1">
          <MessageCircle className="w-3.5 h-3.5 text-accent" />
          WeChat: cigardomtabaka
        </span>
      </div>
    </div>
  );
}
