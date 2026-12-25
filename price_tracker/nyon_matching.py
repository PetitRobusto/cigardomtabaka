"""Deterministic Nyon matches. No fuzzy fallback for publishable offers."""
import json
import re
from collections import defaultdict

from cigars.packaging import declared_box_sizes

from .matcher import _basic_normalize


def key(text):
    return _basic_normalize(text.replace('°', 'o').replace('’', "'").replace('–', '-'))


def identity(cigar):
    english = re.split(r'\s+[\u4e00-\u9fff]', cigar.english_name)[0]
    return key(cigar.brand), key(english)


# Exact brand-scoped labels only. Do not remove "Open", "Serie" or model
# numbers from arbitrary names (e.g. Open Club and Club are different).
_ALIASES = {
    'cohiba': {
        **{f'siglo{i}': 'siglo' + roman for i, roman in enumerate(
            ('i', 'ii', 'iii', 'iv', 'v', 'vi'), 1)},
        **{f'behike{n}': f'bhk{n}' for n in (52, 54, 56)},
        **{f'maduro{m}5': m for m in ('genios', 'magicos', 'secretos')},
    },
    'bolivar': {'no3': 'bolivartubosno3', 'tubosno2': 'bolivartubosno2'},
    'elreydelmundo': {'halfcup': 'demitasse'},
    'diplomaticos': {'no2': 'diplomaticosno2'},
    'fonseca': {'no1': 'fonsecano1'},
    'hupmann': {'no2': 'upmannno2', 'connossieurno1': 'connoisseurno1'},
    'hoyodemonterrey': {'petitrobusto': 'petitrobustos', 'hoyoderioseco': 'lehoyoderioseco',
                        'themayorshoyo': 'lehoyodumaire', 'theslbdeputyshoyo': 'lehoyodudepute'},
    'juanlopez': {'150aniversarioseleccionespecial': 'seleccionespecial'},
    'joselpiedra': {'smallcazadores': 'petitcazadores', 'smallcaballeros': 'petitcaballeros'},
    'lagloriacubana': {'goldmedalno4': 'medailledorno4'},
    'montecristo': {
        **{f'no{i}': f'montecristono{i}' for i in range(1, 6)},
        **{'open' + m: m for m in ('junior', 'master', 'eagle', 'regata', 'slam')},
        **{'linea1935' + m: m for m in ('dumas', 'leyenda', 'maltes')},
        'especialno2': 'montecristoespecialesno2', 'especial': 'montecristoespecial',
        'tubos': 'montecristotubos', 'a': 'montecristo"a"', 'mediacoronatin': 'mediacorona',
    },
    'partagas': {
        **{'lineamaestra' + m: m for m in ('maestro', 'origen', 'rito')},
        'deluxe': 'partagasdeluxe', 'clubseries': 'serieclub',
        'lcdhexclusivesalomones': 'salomones',
    },
    'punch': {'48': 'punch48', 'punch': 'punchpunch'},
    'quintero': {'londonextra': 'londresextra'},
    'ramonallones': {'speciallyselected': 'allonesspeciallyselected', 'superiores': 'allonessuperiores'},
    'romeoyjulieta': {
        **{f'no{i}': f'romeono{i}' for i in range(1, 4)},
        **{'lineadeoro' + m: m for m in ('dianas', 'hidalgos', 'nobles')},
        **{m + 'churchill': m + 'churchills' for m in ('', 'short', 'wide')},
        'amantesgiftbox': 'amantes', 'cazadoresa/f': 'cazadores',
    },
    'sancristobal': {'delahabanaprado': 'prado'},
}

# Portable identity for cross-database verification: ignore localized CJK
# suffixes and lifecycle metadata that can drift between dev and production.
def portable_fields(brand, english_name, status='', release_type=''):
    brand_key = key(brand or '')
    english = re.split(r'\s+[\u4e00-\u9fff]', english_name or '')[0]
    model = _ALIASES.get(brand_key, {}).get(key(english), key(english))
    return brand_key, model, status or '', release_type or ''


# A year alone does not identify a release. Match only reviewed labels,
# requiring the corresponding release series and declared quantity too.
_SPECIAL = {
    ('sancristobal', 'delahabana20aniversariolcdh'): ('20aniversario', 'Commemorative Release'),
    ('trinidad', 'cabildosedicionlimitada2024vintage'): ('cabildos', 'Limited Edition Series'),
    ('cohiba', 'siglodeoroyearoftherabbit'): ('siglodeoro', 'Chinese Year Series'),
    ('montecristo', 'brillantesyearofthedragon'): ('brillantes', 'Chinese Year Series'),
    ('partagas', 'cedrosyearofthesnake'): ('cedros', 'Chinese Year Series'),
    ('hupmann', 'magnum52yearofthetiger'): ('magnum52', 'Chinese Year Series'),
    ('cohiba', 'esplendidosgranreservacosecha2017'): ('esplendidos', 'Grand Reserve Series'),
    ('montecristo', 'edmundoreservacosecha2018'): ('edmundo', 'Reserve Series'),
    ('partagas', 'serieeno2granreservacosecha2015'): ('serieeno2', 'Grand Reserve Series'),
    ('hupmann', 'sirwinstongranreservacosecha2011'): ('sirwinston', 'Grand Reserve Series'),
    ('bolivar', 'belicososfinosreservacosecha2016'): ('belicososfinos', 'Reserve Series'),
    ('romeoyjulieta', 'churchillreservacosecha2008'): ('churchill', 'Reserve Series'),
    ('cohiba', 'robustoreservacosecha2014'): ('robusto', 'Reserve Series'),
    ('porlarranaga', 'intemporalesersuisse2023'): ('intemporales', 'Regional Edition Series'),
    ('ramonallones', 'phoenicio40thanniverlebanon2019vintage'): ('phoenicio40', 'Regional Edition Series'),
}
_LIMITED = {
    ('montecristo', 'elba'): '2025', ('trinidad', 'cabildos'): '2024',
    ('bolivar', 'regentes'): '2021', ('cohiba', '55aniversario'): '2021',
    ('cohiba', 'talisman'): '2017', ('hupmann', 'propios'): '2018',
    ('hupmann', 'magnumfinite'): '2024', ('hoyodemonterrey', 'monterreyesno4'): '2021',
    ('montecristo', 'supremos'): '2019', ('punch', 'princesas'): '2025',
    ('punch', 'regiosdepunch'): '2017', ('quaidorsay', 'senadores'): '2019',
    ('ramonallones', 'absolutos'): '2024', ('ramonallones', 'allonesno2'): '2019',
    ('romeoyjulieta', 'capuletos'): '2016',
}


def _target(brand, product):
    title = key(product)
    if (brand, title) in _SPECIAL:
        return _SPECIAL[brand, title]
    edition = re.fullmatch(r'(.+?)(?:edicionlimitada|limitededition)(\d{4})', title)
    if edition and _LIMITED.get((brand, edition[1])) == edition[2]:
        return edition[1], 'Limited Edition Series'
    mini = re.fullmatch(r'(club|mini)(?:tin(?:collection)?)?limitededition(20\d\d)(?:collection)?', title)
    if mini:
        return mini[1] + mini[2] + 'edition', 'numbered'
    product = re.sub(r'\s+(?:SLB|SBN|BN|CAB|Case|Etui|cello|LCDH)$', '', product, flags=re.I)
    # Petit Tubos and Montecristo Tubos are model names in their own right.
    if not (brand == 'montecristo' and key(product) == 'petittubos'):
        product = re.sub(r'\s+Tubos$', '', product, flags=re.I)
    model = key(product)
    return _ALIASES.get(brand, {}).get(model, model), None



# Reviewed differences between the title and the final WooCommerce slug.
# Keep the brand and model number in every exception.
_SLUG_LABELS = {
    'montecristominitinlimitededition2025collection': 'montecristominitincollectionlimitededition2025',
    'ramonallonesphoenicio40thanniverlebanon2019vintage': 'ramonallonesphoenicio40thanniverliban2019vintage',
    'partagasclubseries': 'partagasserieclub',
    'quinterolondonextra': 'quinterolondresextra',
    'bolivarregentesedicionlimitada2021': 'bolivarregenteseditionlimitada2021',
    'elreydelmundohalfcup': 'elreydelmundodemitasse',
    'gloriacubanagoldmedalno4': 'gloriacubanamedailledorno4',
    'hupmannconnossieurno1slb': 'hupmannconnoisseurno1slb',
    'hupmannconnossieurblcdh': 'hupmannconnossieurb',
    'hoyodemonterreythemayorshoyoslb': 'hoyodemonterreydumaire',
    'hoyodemonterreyeleganteslcdh': 'hoyodemonterreyeleganteslacasadelhabano',
    'hoyodemonterreyepicureno1tubos': 'hoyodemepicureno1at',
    'hoyodemonterreyhoyoderiosecotubos': 'hoyodemonterreylehoyoderiosecotubos',
    'hoyodemonterreylehoyodesanjuanslb': 'lehoyodesanjuanslb',
    'hoyodemonterreytheslbdeputyshoyo': 'lehoyodudeputeslb',
    'joselpiedrasmallcaballeroscase': 'joselpiedrapetitcaballeros',
    'joselpiedrasmallcazadorescase': 'joselpiedrapetitcazadores',
    'montecristomediacoronatin': 'montecristomediascoronastin',
    'partagaslcdhexclusivesalomones': 'partagassalomones',
    'ramonallonesallonesno2edicionlimitada2019': 'ramonallonesallonesno2',
    'romeoyjulietacazadoresa/f': 'romeoyjulietacazadoresaf',
    'romeoyjulietawidechurchill': 'romeowidechurchills',
    'sancristobaldelahabanaprado': 'sancristobaldelahabanoprado',
}


def link_matches(item):
    """Compare entire slugs at token boundaries, including the pack when present."""
    title = item.raw_data['title_original']
    name, pack = title.rsplit(' (', 1)
    label = key(name)
    names = {label, _SLUG_LABELS.get(label, label)}
    names.add(label.removesuffix('case'))
    if label.endswith('tubos'):
        names.add(label.removesuffix('tubos') + 'at')
        names.add(label + 'at')
    for src, dest in [('romeoyjulieta', 'romeo'), ('cohibabehike', 'cohibabhk'),
                      ('florderafaelgonzalez', 'rafaelgonzalez')]:
        names.update(dest + n[len(src):] for n in list(names) if n.startswith(src))
    pack = re.sub(r'\s+', '', pack[:-1].lower().replace('×', 'x'))
    suffixes = {pack, str(item.box_size)}
    if 'x' in pack:
        inner = pack.split('x')[1]
        suffixes.update({inner, inner + pack})
    slug = item.url.rstrip('/').rsplit('/', 1)[-1]
    # Some legacy permalinks have no quantity, or a WP duplicate suffix.
    if key(slug) in names:
        return True
    for match in re.finditer('-', slug):
        if key(slug[:match.start()]) in names:
            tail = slug[match.end():]
            if key(tail) in suffixes or (tail.endswith('-2') and key(tail[:-2]) in suffixes):
                return True
    return False


def _pack(cigar, item):
    pack = cigar.packagings
    if isinstance(pack, str):
        try:
            pack = json.loads(pack)
        except ValueError:
            return None
    if isinstance(pack, dict) and not isinstance(pack.get('box_sizes'), list):
        return None
    # Exact 10 x 5 card + permalink and reviewed local history. Neither
    # label grants a general 50-stick pack to other vendors or releases.
    if (cigar.status == 'Current' and not cigar.release_type and item.box_size == 50
            and item.raw_data['title_original'].endswith(' (10×5)')
            and (*identity(cigar), item.url.split('/en/boutique/')[-1]) in {
                ('montecristo', 'puritos', 'cigares-cubains/montecristo/montecristo-linea-clasica/montecristo-puritos-10x5/'),
                ('partagas', 'seriepuritos', 'cigares-cubains/partagas/partagas-linea-clasica/partagas-serie-puritos-10x5/'),
            }):
        return '多盒装'
    sizes = declared_box_sizes(pack)
    if not sizes:
        return None
    raw = pack.get('raw', '') if isinstance(pack, dict) else ''
    statements = raw.lower().split('. ') if isinstance(raw, str) else []
    title = item.raw_data['title_original']
    bundle = re.search(r'\((\d+)\s*[×Xx]\s*(\d+)\)$', title)
    if bundle and int(bundle[1]) * int(bundle[2]) != item.box_size:
        return None
    # Keep the packaging evidence in one declaration. A box of 15 and
    # another size in tubes do not prove a display of five tubed triples.
    tubes = re.search(r'\bTubos\b', item.raw_data['product'], re.I)
    if tubes:
        statements = [s for s in statements if 'tub' in s]
    elif bundle or item.box_size not in sizes:
        statements = [s for s in statements if 'tub' not in s]
    # Machine-made Short listings declare only the outer quantity in
    # the structured catalog. Keep the vendor's exact split and full price.
    if (bundle and isinstance(pack, list) and not tubes and item.box_size in sizes
            and cigar.status == 'Current' and (*identity(cigar), bundle[1], bundle[2]) in {
                ('cohiba', 'wideshort', '10', '6'), ('trinidad', 'wideshort', '10', '6'),
                ('trinidad', 'short', '10', '10'),
            }):
        return '多盒装'
    if bundle and int(bundle[2]) not in sizes:
        statements = [s for s in statements if re.search(
            rf'\bof {item.box_size}\b[^.]*?\b{bundle[1]} [^.]*?(?:packs|tins) of {bundle[2]}\b', s)]
        if not statements:
            return None
    if item.box_size in sizes and (not tubes or any(
            re.search(rf'\bof {item.box_size}\b', s) for s in statements)):
        return '整盒'
    if (bundle and cigar.status == 'Current' and int(bundle[2]) in sizes
            and (not tubes or any(re.search(rf'\bof {bundle[2]}\b', s) for s in statements))):
        return '多盒装'
    if not bundle and any(re.search(rf'\b(?:packs|tins) of {item.box_size}\b', s) for s in statements):
        return '内盒'
    return None


_REGULAR_PATHS = {
    ('montecristo', 'doubleedmundo'): '/montecristo/montecristo-linea-edmundo/montecristo-double-edmundo-10/',
    ('partagas', 'seriedno5'): '/partagas/partagas-serie-d/partagas-serie-d-no-5-25/',
}


class NyonIndex:
    def __init__(self, catalog):
        self.models = defaultdict(list)
        for cigar in catalog:
            brand, model = identity(cigar)
            model = re.sub(r'^(club|mini)(20\d\d)le$', r'\1\2edition', model)
            self.models[brand, model].append(cigar)

    def resolve(self, item):
        brand = key(item.raw_data['brand'])
        model, series = _target(brand, item.raw_data['product'])
        candidates = self.models[brand, model]
        if series == 'numbered':
            candidates = [c for c in candidates if c.release_type == 'Limited Edition Series']
        elif series:
            candidates = [c for c in candidates if c.status == 'Special Releases' and c.release_type == series]
        if not candidates:
            return None, '版本待核' if series or re.search(
                'vintage|vault|reserva|limitada|edition|jar|anejados|coleccion', model
            ) else '名称待核'
        fits = [(c, _pack(c, item)) for c in candidates]
        fits = [(c, pack) for c, pack in fits if pack]
        if not fits:
            return None, '盒规待核'
        if len(fits) > 1:
            # An explicitly boxed standard line can be distinguished from
            # anniversary humidors or numbered reserves by the source path.
            regular = [c for c, _ in fits if c.status == 'Current' and not c.release_type]
            path = _REGULAR_PATHS.get((brand, model))
            if not series and len(regular) == 1 and path and item.url.endswith(path):
                return regular[0], '常规系列'
            return None, '同名多款'
        cigar, pack = fits[0]
        if series:
            return cigar, '特别发行'
        if cigar.status not in ('Current', 'Discontinued') or cigar.release_type:
            return None, '版本待核'
        if cigar.status == 'Discontinued':
            if any(c.status == 'Current' for c in candidates) or (brand, model) == ('porlarranaga', 'picadores'):
                return None, '同名多款'
            return cigar, '停产款'
        if pack != '整盒':
            return cigar, pack
        return cigar, '同名同规' if model == key(item.raw_data['product']) else '名称规范化'
