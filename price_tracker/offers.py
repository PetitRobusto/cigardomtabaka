"""Normalize vendor identifiers before consulting historical matches."""
import re
from urllib.parse import quote, urlsplit, urlunsplit

from cigars.models import Cigar

from .matcher import _basic_normalize


def _restore_numbered_tubos(slug, name, raw):
    """Older HYH snapshots dropped Tubos from this numbered model."""
    title = raw.get('title')
    if (slug == 'hyhpuro' and isinstance(title, str) and isinstance(name, str)
            and re.fullmatch(r'bol[ií]var no\.?2(?: \d+s)?', name, re.I)
            and re.match(r'^bol[ií]var tubos no\.?2\b', title, re.I)):
        return re.sub(r' no', ' Tubos No', name, count=1, flags=re.I)
    return name


def _unlisted_jar(slug, name):
    # The aged 19-stick Sevilla jar is absent from both catalogs.
    return (slug in {'vipcigars', 'cigarone'} and isinstance(name, str)
            and _basic_normalize(name) == 'romeoyjulietashortchurchillssevillajar')


def prepare_offer(source, item):
    if _unlisted_jar(source.slug, item.name):
        return False
    raw = item.raw_data
    title = raw.get('title') or raw.get('title_original') or raw.get('coh_name') or item.name
    item.name = _restore_numbered_tubos(source.slug, item.name, raw)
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


# Only exact observed titles. Qualifiers for limited releases, jars and
# special editions must survive and go through the regular matcher.
_EXACT = {
    **{f'partagaslineamaestra{model.lower()}': ('Partagás', model)
       for model in ('Maestro', 'Origen', 'Rito')},
    **{key: ('Ramón Allones', 'Allones Specially Selected') for key in (
        'ramonallonesspeciallyselected', 'ramonallonesramonallonesspeciallyselected',
        'ramonallonesramonallonesspeciallyselectedslb')},
}
_SPECIAL = {
    'montecristoelbalimitededition2025': ('Montecristo', 'Elba'),
    'montecristocarmen250aniversariorealfabricadetabacosdesevilla': ('Montecristo', 'Carmen'),
}
_HYH_EXACT = {
    **_SPECIAL,
    'cohibawideshorthumidorlimitededition2024': ('Cohiba', 'Wide Short Humidor 2024LE'),
    'bolivartubosno2': ('Bolívar', 'Bolívar Tubos No.2'),
    'punchpetitcoronations': ('Punch', 'Petit Coronations'),
    'romeoyjulietacedrosdeluxeno2': ('Romeo y Julieta', 'Cedros de Luxe No.2'),
    'romeoyjulietacedrosdeluxeno3': ('Romeo y Julieta', 'Cedros de Luxe No.3'),
    'joselpiedrapetitcazadores': ('José L. Piedra', 'Petit Cazadores'),
    'montecristoswideedmundo': ('Montecristo', 'Wide Edmundo'),
    **{f'montecristo{size.lower()}edmundo': ('Montecristo', f'{size} Edmundo')
       for size in ('Double', 'Petit', 'Wide')},
    **{f'romeoyjulieta{size.lower()}{spelling}': ('Romeo y Julieta', f'{size} Churchills')
       for size in ('Short', 'Petit', 'Wide') for spelling in ('churchills', 'churchils')},
}


def exact_target(slug, title):
    if not isinstance(title, str) or not title:
        return None
    if slug not in {'coh_china', 'cigarone', 'hyhpuro', 'lcdh_dl', 'vipcigars'}:
        return None
    if slug == 'hyhpuro':
        title = re.sub(r'\s+\d+s$', '', title, flags=re.I)
    key = _basic_normalize(title)
    if slug == 'hyhpuro' and key in _HYH_EXACT:
        return _HYH_EXACT[key]
    if slug == 'vipcigars':
        if key == 'romeoyjulietashortchurchillstubos':
            return 'Romeo y Julieta', 'Short Churchills'
        for number in (2, 3):
            if key == f'romeoyjulietano{number}tubos':
                return 'Romeo y Julieta', f'Romeo No.{number}'
    if (slug, key) in {
        ('cigarone', 'hupmanncoronasmajortubos'),
        ('vipcigars', 'hupmannhupmanncoronasmajor'),
        ('hyhpuro', 'hupmanncoronasmajors'),
    }:
        return 'H. Upmann', 'Coronas Major'
    return _EXACT.get(key)


def mismatched_offer(snap):
    raw = snap.raw_data if isinstance(snap.raw_data, dict) else {}
    name = _restore_numbered_tubos(snap.source.slug, raw.get('_match_name'), raw)
    if _unlisted_jar(snap.source.slug, name):
        return True
    target = exact_target(snap.source.slug, name)
    if not target:
        return False
    brand, name = target
    status = "Special Releases" if target in _SPECIAL.values() else "Current"
    return (_basic_normalize(snap.cigar.brand) != _basic_normalize(brand)
            or _basic_normalize(snap.cigar.english_name) != _basic_normalize(name)
            or (brand not in {'Ramón Allones', 'Punch', 'H. Upmann'} and snap.cigar.status != status))


def _unique_cigar(brand, name, status='Current'):
    matches = list(Cigar.objects.filter(deleted_at__isnull=True, brand__iexact=brand, english_name__iexact=name,
                                        status=status)[:2])
    return matches[0] if len(matches) == 1 else None


def match_offer(source, item, cache, matcher):
    raw = item.raw_data
    if source.slug == 'lcdh_nyon' and 'nyon_target' in raw:
        from .nyon_catalog import verified_target
        return verified_target(item, cache, matcher)
    target = exact_target(source.slug, item.name)
    if target:
        brand, model = target
        allowed = {_basic_normalize(brand)}
        if source.slug == 'hyhpuro':
            allowed.add(_basic_normalize(brand.split()[0]))
            if brand == 'Montecristo':
                allowed.add('montecristos')
        if raw.get('brand') and _basic_normalize(raw['brand']) not in allowed:
            return None
        if brand in {'Ramón Allones', 'Punch', 'H. Upmann'}:
            # Allow unique discontinued models. Catalogs differ on lifecycle status.
            options = list(Cigar.objects.filter(deleted_at__isnull=True, brand=brand, english_name__iexact=model)[:2])
            return options[0] if len(options) == 1 else None
        if target in _SPECIAL.values():
            return _unique_cigar(brand, model, status='Special Releases')
        return _unique_cigar(brand, model)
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
            return _unique_cigar(brand, target)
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
        candidates = Cigar.objects.filter(deleted_at__isnull=True, brand__iexact=brand, status='Current',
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
            return Cigar.objects.filter(deleted_at__isnull=True, brand__iexact='Montecristo', english_name__iexact=intended).first()
    cached = cache.get(item)
    if cached is not None:
        return cached
    candidate = matcher.match_cigar(item)
    if candidate and cache.accepts_replacement(item, candidate, matcher._catalog):
        return candidate
    return None
