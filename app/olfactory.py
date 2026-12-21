import json
import re
import time
import unicodedata
import urllib.parse
import urllib.request


def _strip_accents(text):
    if not text:
        return ''
    nfkd = unicodedata.normalize('NFKD', str(text))
    return ''.join(c for c in nfkd if not unicodedata.combining(c))


def _norm_text(text):
    cleaned = _strip_accents(text).lower()
    cleaned = re.sub(r'[^a-z0-9\s]+', ' ', cleaned)
    return re.sub(r'\s+', ' ', cleaned).strip()


# Bilingual (ES/EN/FR) perfumery keyword bank.
# Every keyword is matched with word boundaries so short roots never cause substring false positives.
AROMA_FAMILIES = {
    'Cítrica': [
        'limón', 'lima', 'naranja', 'pomelo', 'bergamota', 'mandarina', 'toronja',
        'cítrico', 'cítrica', 'citrus', 'citrico', 'citrica', 'cidra', 'yuzu',
        'neroli', 'petitgrain', 'verbena', 'tangerina', 'clementina', 'kumquat',
        'limoncello', 'citronela', 'calamansí', 'naranja sanguina',
        # EN / FR
        'lemon', 'lime', 'orange', 'grapefruit', 'bergamot', 'mandarin', 'tangerine',
        'citron', 'blood orange', 'bitter orange', 'bigarade', 'cedrat', 'pomelo',
        'neroli', 'mandarino', 'limoni', 'agrume', 'agrumes',
    ],
    'Floral': [
        'rosa', 'jazmín', 'violeta', 'lirio', 'gardenia', 'magnolia', 'peonía',
        'peonia', 'azahar', 'geranio', 'ylang', 'ylang-ylang', 'azucena', 'fresia',
        'narciso', 'jacinto', 'mimosa', 'camelia', 'loto', 'orquídea', 'tuberosa',
        'lavanda', 'madreselva', 'iris', 'clavel', 'crisantemo', 'dalia', 'floral',
        'caléndula', 'margarita', 'heliotropo', 'frangipani', 'nardos', 'flor de loto',
        'flor de almendro', 'flor de cerezo', 'osmanthus', 'pétalo', 'pétalos',
        'amapola', 'flor de manzano', 'flor del peral', 'flor de naranjo', 'flores blancas',
        # EN / FR
        'rose', 'jasmine', 'violet', 'lily', 'peony', 'orange blossom', 'geranium',
        'freesia', 'narcissus', 'hyacinth', 'orchid', 'tuberose', 'honeysuckle',
        'carnation', 'heliotrope', 'petal', 'petals', 'fleur', 'fleurs', 'bloom',
        'blooming', 'flora', 'white floral', 'white flowers', 'sakura', 'cherry blossom',
        'tiare', 'tiaré', 'lotus', 'muguet', 'lily of the valley', 'lilac', 'lila',
    ],
    'Amaderada': [
        'cedro', 'sándalo', 'pino', 'pachulí', 'patchouli', 'madera', 'maderas',
        'vetiver', 'roble', 'abedul', 'caoba', 'secuoya', 'guayaco', 'palo santo',
        'ébano', 'nogal', 'teca', 'cachemira', 'oud', 'agarwood', 'akigalawood',
        'abeto', 'ciprés', 'musgo', 'encina', 'haya', 'arce', 'bambú', 'woody',
        'bois', 'bosque', 'amaderado', 'amaderada', 'madera de cedro', 'madera de sándalo',
        'madera de guayaco', 'madera de cachemira', 'madera de oud', 'iso e super',
        # EN / FR
        'cedar', 'cedarwood', 'sandalwood', 'pine', 'wood', 'woods', 'oak', 'birch',
        'mahogany', 'guaiac', 'guaiac wood', 'ebony', 'cashmere wood', 'cypress',
        'fir', 'moss', 'bamboo', 'driftwood', 'papyrus', 'papiro', 'woodland', 'boise',
    ],
    'Oriental / Especiada': [
        'vainilla', 'ámbar', 'ambar', 'incienso', 'mirra', 'benjuí', 'canela',
        'clavo', 'clavo de olor', 'nuez moscada', 'cardamomo', 'pimienta',
        'pimienta rosa', 'pimienta negra', 'almizcle', 'resina', 'resinas',
        'opoponax', 'bálsamo', 'tolú', 'estoraque', 'azafrán', 'comino', 'cúrcuma',
        'especia', 'especias', 'especiado', 'especiada', 'ambarado', 'ambarada',
        'oriental', 'ambreta', 'anís', 'regaliz', 'tabaco', 'cumarina', 'haba tonka',
        'tonka', 'jengibre', 'cilantro', 'pimentón', 'masala', 'ambroxan', 'amberwood',
        'ámbar gris', 'ambergris', 'olíbano', 'elemi', 'elemí', 'ládano',
        # EN / FR
        'vanilla', 'amber', 'incense', 'myrrh', 'benzoin', 'cinnamon', 'clove',
        'nutmeg', 'cardamom', 'pepper', 'pink pepper', 'black pepper', 'musk',
        'resin', 'balsam', 'saffron', 'cumin', 'spice', 'spices', 'spicy', 'anise',
        'licorice', 'tobacco', 'coumarin', 'tonka bean', 'ginger', 'coriander',
        'olibanum', 'frankincense', 'labdanum', 'bakhoor', 'oudh', 'ambrée', 'epice',
    ],
    'Fougère / Aromática': [
        'fougère', 'fougere', 'helecho', 'musgo de roble', 'salvia', 'hierba',
        'hierbas', 'herbal', 'tomillo', 'romero', 'albahaca', 'aromática',
        'aromático', 'artemisa', 'ajenjo', 'absenta', 'eucalipto', 'menta',
        'hierbabuena', 'yerbabuena', 'laurel', 'hoja verde', 'hojas verdes',
        'té verde', 'té negro', 'té blanco', 'mate', 'orégano', 'estragón',
        'angélica', 'hinojo', 'enebro', 'bayas de enebro', 'esclarea', 'lavandín',
        # EN / FR
        'fern', 'oakmoss', 'sage', 'clary sage', 'herb', 'herbs', 'thyme',
        'rosemary', 'basil', 'aromatic', 'artemisia', 'wormwood', 'absinthe',
        'eucalyptus', 'mint', 'peppermint', 'spearmint', 'bay leaf', 'green tea',
        'black tea', 'white tea', 'juniper', 'juniper berries', 'lavender', 'lavandin',
        'galbanum', 'gálbano', 'tarragon', 'fennel', 'green notes', 'notas verdes',
    ],
    'Chipre / Cuero': [
        'chipre', 'chypre', 'cuero', 'gamuza', 'ante', 'brea', 'alquitrán',
        'ahumado', 'ahumada', 'castóreo', 'civet', 'algalia', 'coriáceo',
        'jara', 'musgo de encina', 'leather', 'cuir', 'humo', 'tabaco rubio',
        'incienso ahumado', 'suede', 'smoky', 'smoke', 'birch tar', 'saffiano',
        'cuero negro', 'cuero ruso', 'russian leather', 'tuscan leather', 'ombre leather',
    ],
    'Gourmand / Frutal': [
        'caramelo', 'chocolate', 'café', 'miel', 'azúcar', 'praliné', 'avellana',
        'cacao', 'dulce', 'goloso', 'gourmand', 'almendra', 'coco', 'leche',
        'nata', 'crema', 'caramel', 'toffee', 'mazapán', 'turrón', 'chicle',
        'algodón de azúcar', 'galleta', 'ron', 'whisky', 'whiskey', 'licor',
        'cereza', 'frutilla', 'fresa', 'frambuesa', 'arándano', 'mora', 'manzana',
        'pera', 'melocotón', 'durazno', 'ciruela', 'cassis', 'grosella', 'piña',
        'maracuyá', 'mango', 'higo', 'sandía', 'melón', 'fruta', 'frutas',
        'frutal', 'kiwi', 'papaya', 'guayaba', 'lichi', 'zarzamora', 'champaña',
        'cognac', 'coñac', 'amaretto', 'pistacho', 'pistachio', 'dátil', 'dátiles',
        'nuez', 'castaña', 'vainilla dulce', 'malvavisco', 'marshmallow', 'chantilly',
        # EN / FR
        'coffee', 'honey', 'sugar', 'praline', 'hazelnut', 'cocoa', 'sweet',
        'almond', 'coconut', 'milk', 'cream', 'candy', 'cotton candy', 'bubblegum',
        'rum', 'bourbon', 'liquor', 'cherry', 'strawberry', 'raspberry', 'blueberry',
        'blackberry', 'apple', 'pear', 'peach', 'plum', 'blackcurrant', 'pineapple',
        'passionfruit', 'passion fruit', 'fig', 'watermelon', 'melon', 'fruity',
        'lychee', 'litchi', 'champagne', 'dates', 'chestnut', 'cappuccino', 'latte',
        'espresso', 'tiramisu', 'cupcake', 'macaron', 'pastry', 'biscuit', 'wafer',
        'pomegranate', 'granada', 'apricot', 'albaricoque', 'nectarine', 'nectarina',
        'banana', 'plátano', 'guava', 'berries', 'frutos rojos', 'red berries',
    ],
    'Acuática / Fresca': [
        'marino', 'marina', 'notas marinas', 'acuática', 'acuático', 'brisa',
        'brisa marina', 'ozono', 'ozónico', 'ozónica', 'salado', 'sal marina',
        'algas', 'calone', 'cascalone', 'hielo', 'glaciar', 'lluvia', 'rocío',
        'fresco', 'fresca', 'acuoso', 'loto de agua', 'nenúfar', 'bambú de agua',
        'agua de mar', 'agua fresca', 'notas acuáticas', 'oceánico', 'océano',
        # EN / FR
        'marine', 'sea notes', 'sea salt', 'aquatic', 'watery', 'ozonic', 'ozone',
        'breeze', 'ocean', 'oceanic', 'seaweed', 'ice', 'icy', 'glacier', 'rain',
        'dew', 'fresh', 'aqua', 'acqua', 'water lily', 'mineral', 'aldehydes',
        'aldehídos', 'clean', 'limpio', 'jabonoso', 'soapy', 'cool water', 'dive',
    ],
}


def _compile_keyword_patterns():
    compiled = {}
    for family, keywords in AROMA_FAMILIES.items():
        pats = []
        seen = set()
        for kw in keywords:
            norm_kw = _norm_text(kw)
            if not norm_kw or norm_kw in seen:
                continue
            seen.add(norm_kw)
            pats.append(re.compile(r'\b' + re.escape(norm_kw) + r'\b'))
        compiled[family] = pats
    return compiled


_COMPILED_FAMILY_PATTERNS = _compile_keyword_patterns()


# Curated signature perfume dictionary (ordered from specific flankers to general lines).
# Keys are matched against normalized "linea + nombre".
FRAGRANCE_SIGNATURES = [
    # --- LATTAFA ---
    (('khamrah', 'qahwa'), 'Gourmand / Frutal'),
    (('khamrah',), 'Gourmand / Frutal'),
    (('yara', 'candy'), 'Gourmand / Frutal'),
    (('yara', 'tous'), 'Gourmand / Frutal'),
    (('yara', 'moi'), 'Gourmand / Frutal'),
    (('yara',), 'Gourmand / Frutal'),
    (('eclaire',), 'Gourmand / Frutal'),
    (('nebras',), 'Gourmand / Frutal'),
    (('teriaq',), 'Gourmand / Frutal'),
    (('mayar',), 'Gourmand / Frutal'),
    (('qaed', 'al', 'fursan'), 'Gourmand / Frutal'),
    (('honor', 'glory'), 'Gourmand / Frutal'),
    (('bade', 'al', 'oud', 'sublime'), 'Gourmand / Frutal'),
    (('bade', 'al', 'oud', 'amethyst'), 'Oriental / Especiada'),
    (('bade', 'al', 'oud'), 'Oriental / Especiada'),
    (('oud', 'for', 'glory'), 'Oriental / Especiada'),
    (('asad', 'zanzibar'), 'Oriental / Especiada'),
    (('asad', 'bourbon'), 'Oriental / Especiada'),
    (('asad',), 'Oriental / Especiada'),
    (('fakhar', 'rose'), 'Floral'),
    (('fakhar', 'gold'), 'Oriental / Especiada'),
    (('fakhar',), 'Fougère / Aromática'),
    (('maahir', 'legacy'), 'Cítrica'),
    (('maahir', 'black'), 'Chipre / Cuero'),
    (('maahir',), 'Oriental / Especiada'),
    (('velvet', 'oud'), 'Chipre / Cuero'),
    (('raghba',), 'Oriental / Especiada'),
    (('haya',), 'Floral'),
    (('najdia',), 'Acuática / Fresca'),
    (('ramz', 'silver'), 'Oriental / Especiada'),
    (('ramz', 'gold'), 'Oriental / Especiada'),
    (('ana', 'abiyedh', 'rouge'), 'Oriental / Especiada'),
    (('ana', 'abiyedh'), 'Oriental / Especiada'),
    (('ameer', 'al', 'oudh'), 'Amaderada'),
    (('ameer', 'al', 'oud'), 'Amaderada'),
    (('his', 'confession'), 'Oriental / Especiada'),
    (('her', 'confession'), 'Floral'),
    (('lattafa', 'kingdom'), 'Oriental / Especiada'),
    (('the', 'kingdom'), 'Oriental / Especiada'),
    (('liam', 'grey'), 'Amaderada'),
    (('liam', 'blue'), 'Acuática / Fresca'),
    (('lattafa', 'atlas'), 'Acuática / Fresca'),
    (('vintage', 'radio'), 'Amaderada'),
    (('art', 'of', 'arabia'), 'Acuática / Fresca'),
    (('lattafa', 'pisa'), 'Cítrica'),
    (('lattafa', 'angham'), 'Gourmand / Frutal'),
    (('lattafa', 'shaheen'), 'Gourmand / Frutal'),
    (('lattafa', 'hayaati'), 'Amaderada'),
    (('lattafa', 'ejazzi'), 'Cítrica'),
    (('lattafa', 'sheikh', 'shuyukh'), 'Oriental / Especiada'),
    (('lattafa', 'khalta'), 'Oriental / Especiada'),
    (('lattafa', 'qaa', 'ed'), 'Oriental / Especiada'),
    (('lattafa', 'suqraat'), 'Acuática / Fresca'),
    (('lattafa', 'al', 'nashama'), 'Oriental / Especiada'),
    (('lattafa', 'eternal', 'oud'), 'Oriental / Especiada'),
    (('lattafa', 'nebras'), 'Gourmand / Frutal'),
    (('lattafa', 'ajwad'), 'Gourmand / Frutal'),
    (('lattafa', 'mousuf'), 'Amaderada'),
    (('lattafa', 'badee'), 'Oriental / Especiada'),

    # --- ARMAF ---
    (('club', 'de', 'nuit', 'milestone'), 'Acuática / Fresca'),
    (('club', 'de', 'nuit', 'sillage'), 'Acuática / Fresca'),
    (('club', 'de', 'nuit', 'iconic'), 'Amaderada'),
    (('club', 'de', 'nuit', 'untold'), 'Oriental / Especiada'),
    (('club', 'de', 'nuit', 'imperiale'), 'Floral'),
    (('club', 'de', 'nuit', 'woman'), 'Floral'),
    (('club', 'de', 'nuit', 'women'), 'Floral'),
    (('club', 'de', 'nuit', 'urban'), 'Fougère / Aromática'),
    (('club', 'de', 'nuit', 'precieux'), 'Chipre / Cuero'),
    (('club', 'de', 'nuit'), 'Chipre / Cuero'),
    (('odyssey', 'mandarin', 'sky'), 'Gourmand / Frutal'),
    (('odyssey', 'aqua'), 'Acuática / Fresca'),
    (('odyssey', 'limoni'), 'Cítrica'),
    (('odyssey', 'mega'), 'Fougère / Aromática'),
    (('odyssey', 'spectre'), 'Oriental / Especiada'),
    (('odyssey', 'hommes'), 'Oriental / Especiada'),
    (('odyssey', 'homme'), 'Oriental / Especiada'),
    (('odyssey', 'tyrant'), 'Amaderada'),
    (('odyssey', 'candee'), 'Gourmand / Frutal'),
    (('odyssey', 'dubai'), 'Gourmand / Frutal'),
    (('tres', 'nuit'), 'Fougère / Aromática'),
    (('armaf', 'hunter'), 'Amaderada'),
    (('armaf', 'ventana'), 'Fougère / Aromática'),
    (('armaf', 'craze'), 'Oriental / Especiada'),
    (('armaf', 'tag', 'him'), 'Amaderada'),
    (('armaf', 'checkmate'), 'Oriental / Especiada'),
    (('armaf', 'connoisseur'), 'Oriental / Especiada'),
    (('armaf', 'island', 'bliss'), 'Gourmand / Frutal'),
    (('armaf', 'yum', 'yum'), 'Gourmand / Frutal'),
    (('armaf', 'shades'), 'Amaderada'),

    # --- AFNAN ---
    (('afnan', '9pm', 'rebel'), 'Gourmand / Frutal'),
    (('afnan', '9', 'pm', 'rebel'), 'Gourmand / Frutal'),
    (('afnan', '9pm'), 'Oriental / Especiada'),
    (('afnan', '9', 'pm'), 'Oriental / Especiada'),
    (('afnan', '9am', 'dive'), 'Acuática / Fresca'),
    (('afnan', '9', 'am', 'dive'), 'Acuática / Fresca'),
    (('afnan', '9am'), 'Cítrica'),
    (('afnan', '9', 'am'), 'Cítrica'),
    (('supremacy', 'in', 'oud'), 'Oriental / Especiada'),
    (('supremacy', 'collector'), 'Chipre / Cuero'),
    (('supremacy',), 'Chipre / Cuero'),
    (('turathi', 'blue'), 'Cítrica'),
    (('turathi', 'brown'), 'Oriental / Especiada'),
    (('turathi', 'electric'), 'Cítrica'),
    (('modest', 'une'), 'Fougère / Aromática'),
    (('rare', 'carbon'), 'Chipre / Cuero'),
    (('rare', 'reef'), 'Acuática / Fresca'),
    (('historic', 'olmeda'), 'Fougère / Aromática'),
    (('historic', 'sahara'), 'Oriental / Especiada'),

    # --- AL HARAMAIN ---
    (('amber', 'oud', 'gold'), 'Gourmand / Frutal'),
    (('amber', 'oud', 'aqua'), 'Acuática / Fresca'),
    (('amber', 'oud', 'bleu'), 'Amaderada'),
    (('amber', 'oud', 'blue'), 'Amaderada'),
    (('amber', 'oud', 'dubai'), 'Oriental / Especiada'),
    (('amber', 'oud'), 'Oriental / Especiada'),
    (('detour', 'noir'), 'Oriental / Especiada'),
    (('detour', 'eco'), 'Amaderada'),
    (('l', 'aventure', 'blanche'), 'Floral'),
    (('l', 'aventure', 'knight'), 'Fougère / Aromática'),
    (('l', 'aventure'), 'Chipre / Cuero'),
    (('laventure',), 'Chipre / Cuero'),

    # --- RASASI ---
    (('hawas', 'fire'), 'Oriental / Especiada'),
    (('hawas', 'black'), 'Chipre / Cuero'),
    (('hawas', 'elixir'), 'Oriental / Especiada'),
    (('hawas', 'tropical'), 'Gourmand / Frutal'),
    (('hawas',), 'Acuática / Fresca'),
    (('shuhrah',), 'Amaderada'),
    (('la', 'yuqawam'), 'Chipre / Cuero'),
    (('fattan',), 'Amaderada'),
    (('daarej',), 'Oriental / Especiada'),

    # --- MAISON ALHAMBRA / FRAGRANCE WORLD / FRENCH AVENUE / ORIENTICA / ZIMAYA / BHARARA ---
    (('jean', 'lowe', 'immortel'), 'Cítrica'),
    (('jean', 'lowe', 'immortal'), 'Cítrica'),
    (('jean', 'lowe', 'vibe'), 'Cítrica'),
    (('jean', 'lowe', 'azure'), 'Acuática / Fresca'),
    (('jean', 'lowe', 'noir'), 'Chipre / Cuero'),
    (('jean', 'lowe', 'ombre'), 'Chipre / Cuero'),
    (('jean', 'lowe', 'matiere'), 'Floral'),
    (('kismet', 'magic'), 'Gourmand / Frutal'),
    (('kismet', 'angel'), 'Gourmand / Frutal'),
    (('kismet', 'moscow'), 'Amaderada'),
    (('kismet',), 'Oriental / Especiada'),
    (('tobacco', 'touch'), 'Oriental / Especiada'),
    (('toscano', 'leather'), 'Chipre / Cuero'),
    (('woody', 'oud'), 'Amaderada'),
    (('lovely', 'cherie'), 'Gourmand / Frutal'),
    (('bright', 'peach'), 'Gourmand / Frutal'),
    (('porto', 'neroli'), 'Cítrica'),
    (('alhambra', 'salvo'), 'Fougère / Aromática'),
    (('alhambra', 'yeah'), 'Fougère / Aromática'),
    (('alhambra', 'glacier'), 'Oriental / Especiada'),
    (('alhambra', 'victorioso'), 'Acuática / Fresca'),
    (('alhambra', 'delilah'), 'Floral'),
    (('baroque', 'rouge'), 'Oriental / Especiada'),
    (('philos', 'pura'), 'Gourmand / Frutal'),
    (('exclusif', 'tabac'), 'Oriental / Especiada'),
    (('sceptre', 'malachite'), 'Gourmand / Frutal'),
    (('sceptre', 'bronzite'), 'Cítrica'),
    (('sceptre', 'oceana'), 'Acuática / Fresca'),
    (('alhambra', 'hercules'), 'Oriental / Especiada'),
    (('alhambra', 'perseus'), 'Amaderada'),
    (('alhambra', 'leyden'), 'Oriental / Especiada'),
    (('maison', 'asrar', 'legacy'), 'Cítrica'),
    (('liquid', 'brun'), 'Gourmand / Frutal'),
    (('vulcan', 'feu'), 'Gourmand / Frutal'),
    (('vulcan', 'baie'), 'Gourmand / Frutal'),
    (('vulcan', 'sable'), 'Oriental / Especiada'),
    (('vulcan',), 'Gourmand / Frutal'),
    (('spectre', 'ghost'), 'Oriental / Especiada'),
    (('spectre', 'wraith'), 'Gourmand / Frutal'),
    (('spectre', 'malachite'), 'Gourmand / Frutal'),
    (('after', 'effect'), 'Oriental / Especiada'),
    (('royal', 'blend'), 'Gourmand / Frutal'),
    (('french', 'avenue', 'aether'), 'Fougère / Aromática'),
    (('fragrance', 'world', 'optimystic'), 'Acuática / Fresca'),
    (('dumont', 'nitro', 'red'), 'Gourmand / Frutal'),
    (('dumont', 'nitro', 'white'), 'Gourmand / Frutal'),
    (('dumont', 'nitro', 'black'), 'Chipre / Cuero'),
    (('dumont', 'nitro', 'blue'), 'Acuática / Fresca'),
    (('sharaf', 'blend'), 'Gourmand / Frutal'),
    (('khadlaj', 'island'), 'Gourmand / Frutal'),
    (('khadlaj', 'shiyaaka'), 'Fougère / Aromática'),
    (('khadlaj', 'cream', 'velvet'), 'Gourmand / Frutal'),
    (('bharara', 'king'), 'Gourmand / Frutal'),
    (('bharara', 'onyx'), 'Amaderada'),
    (('bharara', 'bleu'), 'Cítrica'),
    (('orientica', 'amber', 'rouge'), 'Oriental / Especiada'),
    (('orientica', 'royal', 'amber'), 'Gourmand / Frutal'),
    (('orientica', 'royal', 'bleu'), 'Oriental / Especiada'),
    (('shaghaf', 'oud'), 'Oriental / Especiada'),
    (('al', 'wataniah', 'kayaan'), 'Oriental / Especiada'),
    (('al', 'wataniah', 'shagaf'), 'Oriental / Especiada'),
    (('al', 'wataniah', 'sultan'), 'Oriental / Especiada'),
    (('al', 'wataniah', 'lazuli'), 'Cítrica'),

    # --- DIOR ---
    (('dior', 'sauvage'), 'Fougère / Aromática'),
    (('sauvage',), 'Fougère / Aromática'),
    (('dior', 'homme'), 'Amaderada'),
    (('dior', 'fahrenheit'), 'Chipre / Cuero'),
    (('fahrenheit',), 'Chipre / Cuero'),
    (('miss', 'dior'), 'Floral'),
    (('j', 'adore'), 'Floral'),
    (('jadore',), 'Floral'),
    (('hypnotic', 'poison'), 'Oriental / Especiada'),
    (('pure', 'poison'), 'Floral'),
    (('poison', 'girl'), 'Gourmand / Frutal'),
    (('dior', 'addict'), 'Oriental / Especiada'),
    (('dior', 'joy'), 'Floral'),

    # --- CHANEL ---
    (('bleu', 'de', 'chanel'), 'Amaderada'),
    (('allure', 'homme', 'sport'), 'Acuática / Fresca'),
    (('allure', 'homme'), 'Oriental / Especiada'),
    (('coco', 'mademoiselle'), 'Floral'),
    (('chanel', 'chance'), 'Floral'),
    (('chanel', 'gabrielle'), 'Floral'),
    (('chanel', 'n', '5'), 'Floral'),
    (('chanel', 'no', '5'), 'Floral'),

    # --- GIORGIO ARMANI ---
    (('acqua', 'di', 'gio'), 'Acuática / Fresca'),
    (('acqua', 'di', 'gioia'), 'Acuática / Fresca'),
    (('stronger', 'with', 'you'), 'Oriental / Especiada'),
    (('armani', 'code'), 'Oriental / Especiada'),
    (('armani', 'my', 'way'), 'Floral'),
    (('armani', 'si'), 'Floral'),
    (('terra', 'di', 'gioia'), 'Floral'),

    # --- VERSACE ---
    (('versace', 'eros', 'flame'), 'Oriental / Especiada'),
    (('versace', 'eros', 'energy'), 'Cítrica'),
    (('versace', 'eros'), 'Fougère / Aromática'),
    (('dylan', 'blue'), 'Fougère / Aromática'),
    (('dylan', 'purple'), 'Gourmand / Frutal'),
    (('dylan', 'turquoise'), 'Cítrica'),
    (('versace', 'eau', 'fraiche'), 'Acuática / Fresca'),
    (('versace', 'pour', 'homme'), 'Fougère / Aromática'),
    (('bright', 'crystal'), 'Floral'),
    (('crystal', 'noir'), 'Oriental / Especiada'),
    (('yellow', 'diamond'), 'Floral'),
    (('versace', 'blue', 'jeans'), 'Fougère / Aromática'),
    (('versace', 'dreamer'), 'Oriental / Especiada'),

    # --- PACO RABANNE / RABANNE ---
    (('1', 'million'), 'Oriental / Especiada'),
    (('one', 'million'), 'Oriental / Especiada'),
    (('million', 'gold'), 'Amaderada'),
    (('invictus', 'victory'), 'Oriental / Especiada'),
    (('invictus', 'parfum'), 'Acuática / Fresca'),
    (('invictus',), 'Acuática / Fresca'),
    (('rabanne', 'phantom'), 'Fougère / Aromática'),
    (('rabanne', 'fame'), 'Gourmand / Frutal'),
    (('olympea',), 'Oriental / Especiada'),
    (('lady', 'million'), 'Floral'),
    (('pure', 'xs'), 'Oriental / Especiada'),
    (('black', 'xs'), 'Oriental / Especiada'),
    (('ultraviolet',), 'Oriental / Especiada'),

    # --- JEAN PAUL GAULTIER ---
    (('le', 'male', 'elixir'), 'Oriental / Especiada'),
    (('le', 'male', 'le', 'parfum'), 'Oriental / Especiada'),
    (('ultra', 'male'), 'Oriental / Especiada'),
    (('le', 'male'), 'Oriental / Especiada'),
    (('le', 'beau', 'paradise'), 'Amaderada'),
    (('le', 'beau'), 'Amaderada'),
    (('gaultier', 'scandal'), 'Gourmand / Frutal'),
    (('la', 'belle'), 'Gourmand / Frutal'),
    (('gaultier', 'divine'), 'Floral'),
    (('gaultier', 'classique'), 'Floral'),

    # --- CAROLINA HERRERA ---
    (('good', 'girl', 'blush'), 'Floral'),
    (('very', 'good', 'girl'), 'Gourmand / Frutal'),
    (('good', 'girl'), 'Oriental / Especiada'),
    (('bad', 'boy', 'cobalt'), 'Amaderada'),
    (('bad', 'boy'), 'Oriental / Especiada'),
    (('212', 'vip', 'black'), 'Fougère / Aromática'),
    (('212', 'vip', 'rose'), 'Floral'),
    (('212', 'vip'), 'Oriental / Especiada'),
    (('212', 'heroes'), 'Fougère / Aromática'),
    (('212', 'sexy'), 'Oriental / Especiada'),
    (('212', 'nyc'), 'Floral'),
    (('212', 'men'), 'Amaderada'),
    (('ch', 'men', 'prive'), 'Chipre / Cuero'),
    (('ch', 'men'), 'Oriental / Especiada'),
    (('ch', 'hc'), 'Oriental / Especiada'),
    (('ch', 'pasiones'), 'Oriental / Especiada'),
    (('ch', 'herrera'), 'Oriental / Especiada'),

    # --- YSL ---
    (('ysl', 'y',), 'Fougère / Aromática'),
    (('yves', 'saint', 'laurent', 'y'), 'Fougère / Aromática'),
    (('myslf',), 'Amaderada'),
    (('la', 'nuit', 'de', 'l', 'homme'), 'Oriental / Especiada'),
    (('l', 'homme', 'ysl'), 'Amaderada'),
    (('ysl', 'libre'), 'Floral'),
    (('yves', 'saint', 'laurent', 'libre'), 'Floral'),
    (('black', 'opium'), 'Gourmand / Frutal'),
    (('mon', 'paris'), 'Gourmand / Frutal'),

    # --- DOLCE & GABBANA ---
    (('light', 'blue'), 'Cítrica'),
    (('the', 'one'), 'Oriental / Especiada'),
    (('the', 'only', 'one'), 'Gourmand / Frutal'),
    (('dolce', 'gabbana', 'devotion'), 'Gourmand / Frutal'),
    (('dolce', 'gabbana', 'q'), 'Gourmand / Frutal'),
    (('dolce', 'gabbana', 'k'), 'Amaderada'),
    (('dolce', 'gabbana', 'pour', 'homme'), 'Fougère / Aromática'),
    (('dolce', 'gabbana', 'pour', 'femme'), 'Floral'),
    (('l', 'imperatrice'), 'Gourmand / Frutal'),

    # --- VALENTINO / GIVENCHY / HUGO BOSS / CALVIN KLEIN / MONTBLANC / AZZARO ---
    (('born', 'in', 'roma', 'donna'), 'Floral'),
    (('born', 'in', 'roma', 'coral'), 'Amaderada'),
    (('born', 'in', 'roma'), 'Amaderada'),
    (('voce', 'viva'), 'Floral'),
    (('valentino', 'uomo'), 'Chipre / Cuero'),
    (('givenchy', 'gentleman'), 'Amaderada'),
    (('l', 'interdit'), 'Floral'),
    (('givenchy', 'irresistible'), 'Floral'),
    (('givenchy', 'ange', 'ou', 'demon'), 'Oriental / Especiada'),
    (('givenchy', 'pi'), 'Oriental / Especiada'),
    (('givenchy', 'blue', 'label'), 'Amaderada'),
    (('boss', 'bottled'), 'Amaderada'),
    (('boss', 'the', 'scent'), 'Oriental / Especiada'),
    (('hugo', 'boss', 'alive'), 'Gourmand / Frutal'),
    (('hugo', 'boss', 'hugo'), 'Fougère / Aromática'),
    (('hugo', 'boss', 'in', 'motion'), 'Oriental / Especiada'),
    (('ck', 'one'), 'Cítrica'),
    (('ck', 'be'), 'Fougère / Aromática'),
    (('ck', 'everyone'), 'Cítrica'),
    (('ck', 'in2u'), 'Cítrica'),
    (('calvin', 'klein', 'eternity'), 'Fougère / Aromática'),
    (('calvin', 'klein', 'euphoria'), 'Oriental / Especiada'),
    (('calvin', 'klein', 'obsession'), 'Oriental / Especiada'),
    (('calvin', 'klein', 'escape'), 'Acuática / Fresca'),
    (('calvin', 'klein', 'defy'), 'Amaderada'),
    (('montblanc', 'explorer'), 'Amaderada'),
    (('montblanc', 'legend', 'spirit'), 'Acuática / Fresca'),
    (('montblanc', 'legend'), 'Fougère / Aromática'),
    (('montblanc', 'individuel'), 'Oriental / Especiada'),
    (('montblanc', 'starwalker'), 'Amaderada'),
    (('montblanc', 'signature'), 'Oriental / Especiada'),
    (('azzaro', 'most', 'wanted'), 'Oriental / Especiada'),
    (('azzaro', 'wanted'), 'Amaderada'),
    (('azzaro', 'chrome'), 'Acuática / Fresca'),
    (('azzaro', 'pour', 'homme'), 'Fougère / Aromática'),

    # --- GUCCI / LANCOME / PRADA / BURBERRY / TOM FORD / CREED / MUGLER / BVLGARI ---
    (('gucci', 'flora'), 'Floral'),
    (('gucci', 'bloom'), 'Floral'),
    (('gucci', 'guilty'), 'Amaderada'),
    (('gucci', 'bamboo'), 'Floral'),
    (('la', 'vie', 'est', 'belle'), 'Gourmand / Frutal'),
    (('lancome', 'idole'), 'Floral'),
    (('la', 'nuit', 'tresor'), 'Gourmand / Frutal'),
    (('lancome', 'tresor'), 'Floral'),
    (('lancome', 'miracle'), 'Floral'),
    (('luna', 'rossa', 'black'), 'Oriental / Especiada'),
    (('luna', 'rossa', 'ocean'), 'Acuática / Fresca'),
    (('luna', 'rossa'), 'Fougère / Aromática'),
    (('prada', 'paradoxe'), 'Floral'),
    (('prada', 'l', 'homme'), 'Amaderada'),
    (('prada', 'candy'), 'Gourmand / Frutal'),
    (('burberry', 'hero'), 'Amaderada'),
    (('burberry', 'her'), 'Gourmand / Frutal'),
    (('burberry', 'goddess'), 'Gourmand / Frutal'),
    (('burberry', 'london'), 'Oriental / Especiada'),
    (('burberry', 'touch'), 'Amaderada'),
    (('burberry', 'weekend'), 'Floral'),
    (('burberry', 'brit'), 'Oriental / Especiada'),
    (('tom', 'ford', 'oud', 'wood'), 'Amaderada'),
    (('tom', 'ford', 'ombre', 'leather'), 'Chipre / Cuero'),
    (('tom', 'ford', 'tuscan', 'leather'), 'Chipre / Cuero'),
    (('tom', 'ford', 'tobacco', 'vanille'), 'Oriental / Especiada'),
    (('tom', 'ford', 'black', 'orchid'), 'Oriental / Especiada'),
    (('tom', 'ford', 'lost', 'cherry'), 'Gourmand / Frutal'),
    (('tom', 'ford', 'bitter', 'peach'), 'Gourmand / Frutal'),
    (('tom', 'ford', 'neroli', 'portofino'), 'Cítrica'),
    (('tom', 'ford', 'soleil', 'blanc'), 'Floral'),
    (('creed', 'aventus'), 'Chipre / Cuero'),
    (('silver', 'mountain', 'water'), 'Acuática / Fresca'),
    (('green', 'irish', 'tweed'), 'Fougère / Aromática'),
    (('millesime', 'imperial'), 'Acuática / Fresca'),
    (('virgin', 'island', 'water'), 'Cítrica'),
    (('mugler', 'angel'), 'Gourmand / Frutal'),
    (('mugler', 'alien'), 'Floral'),
    (('mugler', 'a', 'men'), 'Oriental / Especiada'),
    (('bvlgari', 'man', 'in', 'black'), 'Oriental / Especiada'),
    (('bvlgari', 'man', 'wood'), 'Amaderada'),
    (('bvlgari', 'aqva'), 'Acuática / Fresca'),
    (('bvlgari', 'omnia'), 'Floral'),
    (('bvlgari', 'pour', 'homme'), 'Amaderada'),
    (('bvlgari', 'blv'), 'Amaderada'),

    # --- OTHER POPULAR CHILE CATALOG BRANDS ---
    (('l', 'eau', 'd', 'issey'), 'Acuática / Fresca'),
    (('issey', 'miyake'), 'Acuática / Fresca'),
    (('kenzo', 'flower'), 'Floral'),
    (('kenzo', 'homme'), 'Acuática / Fresca'),
    (('kenzo', 'l', 'eau'), 'Acuática / Fresca'),
    (('lacoste', 'blanc'), 'Amaderada'),
    (('lacoste', 'l', '12', '12', 'white'), 'Amaderada'),
    (('lacoste', 'noir'), 'Amaderada'),
    (('lacoste', 'essential'), 'Cítrica'),
    (('lacoste', 'red'), 'Fougère / Aromática'),
    (('lacoste', 'booster'), 'Fougère / Aromática'),
    (('lacoste', 'match', 'point'), 'Amaderada'),
    (('polo', 'blue'), 'Acuática / Fresca'),
    (('polo', 'deep', 'blue'), 'Acuática / Fresca'),
    (('polo', 'red'), 'Oriental / Especiada'),
    (('polo', 'black'), 'Amaderada'),
    (('polo', '67'), 'Amaderada'),
    (('polo', 'sport'), 'Fougère / Aromática'),
    (('ralph', 'club'), 'Amaderada'),
    (('ralph', 'lauren', 'ralph'), 'Floral'),
    (('nautica', 'voyage'), 'Acuática / Fresca'),
    (('nautica', 'blue'), 'Acuática / Fresca'),
    (('nautica', 'classic'), 'Amaderada'),
    (('blue', 'seduction'), 'Acuática / Fresca'),
    (('king', 'of', 'seduction'), 'Acuática / Fresca'),
    (('power', 'of', 'seduction'), 'Fougère / Aromática'),
    (('the', 'icon'), 'Oriental / Especiada'),
    (('golden', 'secret'), 'Oriental / Especiada'),
    (('her', 'secret'), 'Oriental / Especiada'),
    (('antonio', 'banderas', 'mediterraneo'), 'Acuática / Fresca'),
    (('antonio', 'banderas', 'diavolo'), 'Oriental / Especiada'),
    (('antonio', 'banderas', 'spirit'), 'Oriental / Especiada'),
    (('shakira', 'sweet', 'dream'), 'Gourmand / Frutal'),
    (('shakira', 'dance'), 'Gourmand / Frutal'),
    (('shakira', 'rojo'), 'Floral'),
    (('shakira', 'rock'), 'Floral'),
    (('shakira', 's'), 'Oriental / Especiada'),
    (('ariana', 'grande'), 'Gourmand / Frutal'),
    (('billie', 'eilish', '2'), 'Amaderada'),
    (('billie', 'eilish'), 'Gourmand / Frutal'),
    (('sabrina', 'carpenter'), 'Gourmand / Frutal'),
    (('sol', 'de', 'janeiro'), 'Gourmand / Frutal'),
    (('moschino', 'toy', 'boy'), 'Amaderada'),
    (('moschino', 'toy', '2', 'bubble'), 'Gourmand / Frutal'),
    (('moschino', 'toy', '2', 'pearl'), 'Cítrica'),
    (('moschino', 'toy', '2'), 'Floral'),
    (('moschino', 'i', 'love', 'love'), 'Cítrica'),
    (('moschino', 'funny'), 'Cítrica'),
    (('moschino', 'fresh', 'couture'), 'Floral'),
    (('adolfo', 'dominguez', 'agua', 'fresca'), 'Acuática / Fresca'),
    (('adolfo', 'dominguez', 'bambu'), 'Amaderada'),
    (('adolfo', 'dominguez', 'vetiver'), 'Amaderada'),
    (('adolfo', 'dominguez', 'ebano'), 'Amaderada'),
    (('adolfo', 'dominguez', 'citrus'), 'Cítrica'),
    (('adolfo', 'dominguez', 'naranjo'), 'Cítrica'),
    (('adolfo', 'dominguez', 'azahar'), 'Floral'),
    (('adolfo', 'dominguez', 'rosa'), 'Floral'),
    (('halloween', 'man'), 'Oriental / Especiada'),
    (('halloween', 'shot'), 'Oriental / Especiada'),
    (('halloween', 'bliss'), 'Floral'),
    (('halloween',), 'Floral'),
    (('tous', '1920'), 'Amaderada'),
    (('tous', 'man'), 'Oriental / Especiada'),
    (('tous', 'loveme'), 'Floral'),
    (('tous', 'gems'), 'Floral'),
    (('tous',), 'Floral'),
    (('benetton', 'sisterland'), 'Floral'),
    (('benetton', 'united', 'dreams'), 'Fougère / Aromática'),
    (('benetton', 'colors'), 'Floral'),
    (('tommy', 'hilfiger', 'impact'), 'Amaderada'),
    (('tommy', 'girl'), 'Floral'),
    (('tommy', 'hilfiger'), 'Cítrica'),
    (('abercrombie', 'fierce'), 'Fougère / Aromática'),
    (('abercrombie', 'first', 'instinct'), 'Fougère / Aromática'),
    (('coach', 'for', 'men'), 'Amaderada'),
    (('coach', 'blue'), 'Fougère / Aromática'),
    (('coach', 'green'), 'Amaderada'),
    (('coach', 'floral'), 'Floral'),
    (('coach', 'dreams'), 'Floral'),
    (('narciso', 'rodriguez', 'bleu', 'noir'), 'Amaderada'),
    (('narciso', 'rodriguez'), 'Floral'),
    (('spicebomb',), 'Oriental / Especiada'),
    (('flowerbomb',), 'Floral'),
    (('parfums', 'de', 'marly', 'layton'), 'Oriental / Especiada'),
    (('parfums', 'de', 'marly', 'althair'), 'Oriental / Especiada'),
    (('parfums', 'de', 'marly', 'herod'), 'Oriental / Especiada'),
    (('parfums', 'de', 'marly', 'oajan'), 'Gourmand / Frutal'),
    (('parfums', 'de', 'marly', 'pegasus'), 'Oriental / Especiada'),
    (('parfums', 'de', 'marly', 'carlisle'), 'Oriental / Especiada'),
    (('parfums', 'de', 'marly', 'percival'), 'Fougère / Aromática'),
    (('parfums', 'de', 'marly', 'sedley'), 'Acuática / Fresca'),
    (('parfums', 'de', 'marly', 'greenley'), 'Cítrica'),
    (('parfums', 'de', 'marly', 'haltane'), 'Amaderada'),
    (('parfums', 'de', 'marly', 'delina'), 'Floral'),
    (('mancera', 'cedrat', 'boise'), 'Cítrica'),
    (('mancera', 'red', 'tobacco'), 'Oriental / Especiada'),
    (('mancera', 'instant', 'crush'), 'Oriental / Especiada'),
    (('mancera', 'roses', 'vanille'), 'Gourmand / Frutal'),
    (('mancera', 'amore', 'caffe'), 'Gourmand / Frutal'),
    (('mancera', 'french', 'riviera'), 'Acuática / Fresca'),
    (('montale', 'intense', 'cafe'), 'Gourmand / Frutal'),
    (('montale', 'arabians', 'tonka'), 'Oriental / Especiada'),
    (('montale', 'chocolate', 'greedy'), 'Gourmand / Frutal'),
    (('xerjoff', 'naxos'), 'Oriental / Especiada'),
    (('xerjoff', 'erba', 'pura'), 'Gourmand / Frutal'),
    (('xerjoff', 'alexandria'), 'Amaderada'),
    (('xerjoff', 'torino21'), 'Cítrica'),
    (('baccarat', 'rouge'), 'Oriental / Especiada'),
    (('grand', 'soir'), 'Oriental / Especiada'),
    (('oud', 'satin', 'mood'), 'Oriental / Especiada'),
    (('nishane', 'hacivat'), 'Chipre / Cuero'),
    (('nishane', 'ani'), 'Oriental / Especiada'),
    (('gisada', 'ambassador'), 'Oriental / Especiada'),
    (('gisada', 'titanium'), 'Amaderada'),
    (('lorenzo', 'pazzaglia', 'summer', 'hammer'), 'Gourmand / Frutal'),
    (('lorenzo', 'pazzaglia', 'sun', 'gria'), 'Gourmand / Frutal'),
    (('lorenzo', 'pazzaglia', 'black', 'sea'), 'Acuática / Fresca'),
    (('lorenzo', 'pazzaglia', 'van', 'py'), 'Gourmand / Frutal'),
    (('davidoff', 'cool', 'water'), 'Acuática / Fresca'),
    (('ferragamo', 'uomo'), 'Gourmand / Frutal'),
    (('ferragamo', 'acqua', 'essenziale'), 'Acuática / Fresca'),
    (('ferragamo', 'signorina'), 'Floral'),
    (('ferragamo', 'incanto'), 'Gourmand / Frutal'),
    (('mercedes', 'benz', 'club', 'black'), 'Oriental / Especiada'),
    (('mercedes', 'benz', 'select'), 'Amaderada'),
    (('bentley', 'for', 'men', 'intense'), 'Oriental / Especiada'),
    (('bentley', 'for', 'men'), 'Oriental / Especiada'),
    (('rochas', 'moustache'), 'Oriental / Especiada'),
    (('lalique', 'encre', 'noire'), 'Amaderada'),
    (('joop', 'homme'), 'Oriental / Especiada'),
    (('perry', 'ellis', '360', 'red'), 'Oriental / Especiada'),
    (('perry', 'ellis', '360'), 'Acuática / Fresca'),
    (('guess', 'seductive'), 'Oriental / Especiada'),
    (('guess', '1981'), 'Amaderada'),
    (('nina', 'ricci', 'nina'), 'Gourmand / Frutal'),
    (('nina', 'ricci', 'l', 'air', 'du', 'temps'), 'Floral'),
    (('cacharel', 'amor', 'amor'), 'Floral'),
    (('cacharel', 'yes', 'i', 'am'), 'Gourmand / Frutal'),
    (('cacharel', 'noa'), 'Floral'),
    (('britney', 'spears', 'fantasy'), 'Gourmand / Frutal'),
    (('paris', 'hilton', 'can', 'can'), 'Gourmand / Frutal'),
    (('paris', 'hilton', 'heiress'), 'Gourmand / Frutal'),
    (('paris', 'hilton'), 'Gourmand / Frutal'),
    (('juicy', 'couture', 'viva', 'la', 'juicy'), 'Gourmand / Frutal'),
    (('marc', 'jacobs', 'daisy'), 'Floral'),
    (('marc', 'jacobs', 'perfect'), 'Floral'),
    (('chloe', 'nomade'), 'Chipre / Cuero'),
    (('chloe',), 'Floral'),
    (('dkny', 'be', 'delicious'), 'Gourmand / Frutal'),
    (('elizabeth', 'arden', 'green', 'tea'), 'Fougère / Aromática'),
    (('elizabeth', 'arden', '5th', 'avenue'), 'Floral'),
    (('elizabeth', 'arden', 'red', 'door'), 'Floral'),
    (('jimmy', 'choo', 'man'), 'Fougère / Aromática'),
    (('jimmy', 'choo', 'i', 'want', 'choo'), 'Floral'),
    (('jimmy', 'choo', 'fever'), 'Gourmand / Frutal'),
    (('jimmy', 'choo'), 'Chipre / Cuero'),
    (('michael', 'kors', 'wonderlust'), 'Oriental / Especiada'),
    (('michael', 'kors', 'gorgeous'), 'Floral'),
    (('loewe', 'solo'), 'Oriental / Especiada'),
    (('loewe', '7'), 'Amaderada'),
    (('loewe', 'esencia'), 'Amaderada'),
    (('loewe', 'agua'), 'Acuática / Fresca'),
    (('loewe', 'aura'), 'Floral'),
    (('viktor', 'rolf', 'good', 'fortune'), 'Floral'),
    (('azzaro', 'wanted', 'girl'), 'Floral'),
    (('jeanne', 'artes', 'boum'), 'Gourmand / Frutal'),
    (('agatha', 'ruiz', 'de', 'la', 'prada'), 'Gourmand / Frutal'),
    (('victoria', 's', 'secret', 'bombshell'), 'Gourmand / Frutal'),
    (('victoria', 'secret', 'bombshell'), 'Gourmand / Frutal'),
    (('victoria', 'secret', 'bare', 'vanilla'), 'Gourmand / Frutal'),
    (('victoria', 'secret', 'velvet', 'petals'), 'Floral'),
    (('victoria', 'secret', 'pure', 'seduction'), 'Gourmand / Frutal'),
    (('victoria', 'secret', 'love', 'spell'), 'Gourmand / Frutal'),
    (('bath', 'body', 'works'), 'Gourmand / Frutal'),
    (('jo', 'malone', 'wood', 'sage'), 'Acuática / Fresca'),
    (('jo', 'malone', 'english', 'pear'), 'Gourmand / Frutal'),
    (('jo', 'malone', 'peony'), 'Floral'),
    (('jo', 'malone', 'myrrh', 'tonka'), 'Oriental / Especiada'),
    (('jo', 'malone', 'lime', 'basil'), 'Cítrica'),
    (('byredo', 'bal', 'd', 'afrique'), 'Amaderada'),
    (('byredo', 'gypsy', 'water'), 'Amaderada'),
    (('byredo', 'mojave', 'ghost'), 'Floral'),
    (('byredo', 'blanche'), 'Acuática / Fresca'),
    (('initio', 'side', 'effect'), 'Oriental / Especiada'),
    (('initio', 'oud', 'for', 'greatness'), 'Oriental / Especiada'),
    (('initio', 'rehab'), 'Amaderada'),
    (('initio', 'musk', 'therapy'), 'Acuática / Fresca'),
    (('le', 'labo', 'santal', '33'), 'Amaderada'),
    (('le', 'labo', 'another', '13'), 'Amaderada'),
    (('diptyque', 'philosykos'), 'Amaderada'),
    (('diptyque', 'orpheon'), 'Amaderada'),
    (('diptyque', 'fleur', 'de', 'peau'), 'Floral'),
    (('diptyque', 'eau', 'duelle'), 'Oriental / Especiada'),
    (('guerlain', 'l', 'homme', 'ideal'), 'Amaderada'),
    (('guerlain', 'shalimar'), 'Oriental / Especiada'),
    (('guerlain', 'mon', 'guerlain'), 'Oriental / Especiada'),
    (('guerlain', 'aqua', 'allegoria'), 'Cítrica'),
    (('hermes', 'terre', 'd', 'hermes'), 'Amaderada'),
    (('terre', 'd', 'hermes'), 'Amaderada'),
    (('hermes', 'h24'), 'Fougère / Aromática'),
    (('hermes', 'twilly'), 'Floral'),
    (('cartier', 'declaration'), 'Amaderada'),
    (('cartier', 'pasha'), 'Fougère / Aromática'),
    (('cartier', 'la', 'panthere'), 'Chipre / Cuero'),
    (('cartier', 'baiser', 'vole'), 'Floral'),
    (('acne', 'acqua', 'di', 'parma'), 'Cítrica'),
    (('acqua', 'di', 'parma'), 'Cítrica'),
    (('penhaligon',), 'Amaderada'),
    (('roja', 'elysium'), 'Cítrica'),
    (('amouage', 'reflection'), 'Amaderada'),
    (('amouage', 'interlude'), 'Oriental / Especiada'),
    (('amouage', 'jubilation'), 'Oriental / Especiada'),
    (('diesel', 'only', 'the', 'brave'), 'Oriental / Especiada'),
    (('diesel', 'bad'), 'Amaderada'),
    (('diesel', 'fuel', 'for', 'life'), 'Fougère / Aromática'),
    (('diesel', 'loverdose'), 'Oriental / Especiada'),
    (('jean', 'charles', 'brosseau'), 'Floral'),
    (('ted', 'lapidus', 'pour', 'homme'), 'Oriental / Especiada'),
    (('lapidus', 'pour', 'homme'), 'Oriental / Especiada'),
    (('drakkar', 'noir'), 'Fougère / Aromática'),
    (('cool', 'water'), 'Acuática / Fresca'),
    (('clinique', 'happy'), 'Cítrica'),
    (('clinique', 'aromatics'), 'Chipre / Cuero'),
    (('lanvin', 'eclat', 'd', 'arpege'), 'Floral'),
    (('tiffany',), 'Floral'),
    (('escada',), 'Gourmand / Frutal'),
    (('anna', 'sui'), 'Gourmand / Frutal'),
    (('salvador', 'dali'), 'Floral'),
    (('el', 'ganso'), 'Fougère / Aromática'),
    (('scalpers',), 'Amaderada'),
    (('zara', 'vibrant', 'leather'), 'Chipre / Cuero'),
    (('zara', 'red', 'temptation'), 'Oriental / Especiada'),
    (('zara', 'tobacco'), 'Oriental / Especiada'),
    (('zara', 'seoul'), 'Fougère / Aromática'),
    (('zara', 'lisboa'), 'Acuática / Fresca'),
    (('natura', 'kaiak'), 'Acuática / Fresca'),
    (('natura', 'essencial'), 'Amaderada'),
    (('natura', 'homem'), 'Amaderada'),
    (('natura', 'luna'), 'Chipre / Cuero'),
    (('natura', 'ilia'), 'Floral'),
    (('natura', 'kriska'), 'Gourmand / Frutal'),
    (('natura', 'humor'), 'Gourmand / Frutal'),
]


def _score_families_from_text(text, weight=1.0, scores=None):
    if scores is None:
        scores = {}
    norm = _norm_text(text)
    if not norm:
        return scores
    for family, patterns in _COMPILED_FAMILY_PATTERNS.items():
        hits = 0
        for pat in patterns:
            if pat.search(norm):
                hits += 1
        if hits:
            scores[family] = scores.get(family, 0.0) + hits * weight
    return scores


def _classify_family(notas_dict):
    """Return olfactory families ranked by weighted keyword relevance (dominant first)."""
    if not isinstance(notas_dict, dict):
        return []
    weights = {
        'fondo': 1.5,
        'corazon': 1.3,
        'general': 1.2,
        'salida': 1.0,
    }
    scores = {}
    for key, w in weights.items():
        vals = notas_dict.get(key) or []
        if isinstance(vals, str):
            vals = [vals]
        joined = ' '.join(str(v) for v in vals if v)
        if joined:
            _score_families_from_text(joined, weight=w, scores=scores)
    if not scores:
        return []
    # Sort descending by score, deterministic tie-breaker by family name
    return [fam for fam, _sc in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))]


def _parse_notas_list(raw):
    raw = (raw or '').strip().rstrip('.,;:')
    raw = re.sub(r'\s+(?:y|e|and)\s*$', '', raw, flags=re.IGNORECASE)
    items = [
        x.strip().lower()
        for x in re.split(r'\s*[,;•|]\s*|\s+(?:y|e|and)\s+', raw, flags=re.IGNORECASE)
        if x.strip()
    ]
    return [
        i for i in items
        if 2 < len(i) <= 60 and not i.startswith(('nota', 'note'))
    ]


def extract_notes_from_html(html, nombre=''):
    """Extract Spanish or English olfactory notes from product HTML description."""
    if not html and not nombre:
        return {}
    text = re.sub(r'<[^>]+>', ' ', html or '')
    text = re.sub(r'&nbsp;', ' ', text, flags=re.IGNORECASE)
    text = re.sub(r'\s+', ' ', text).strip()

    notas = {'salida': [], 'corazon': [], 'fondo': [], 'general': []}

    # 1) Spanish pyramid
    block_es = re.search(r'(?:las?\s+)?(?:contiene\s+)?(?:con\s+)?notas?\s+de\s+salida', text, re.IGNORECASE)
    if block_es:
        block = text[block_es.start():]
        m_salida = re.search(
            r'notas?\s+de\s+salida\s*(?:son|de|:)?\s*(.+?)(?=\s*(?:las?\s+)?(?:la\s+)?(?:con\s+)?(?:y\s+)?notas?\s+d[ee]l?\s+coraz|\s*(?:las?\s+)?(?:con\s+)?(?:y\s+)?notas?\s+de\s+fondo|\s*$)',
            block,
            re.IGNORECASE,
        )
        if m_salida:
            notas['salida'] = _parse_notas_list(m_salida.group(1))
        m_corazon = re.search(
            r'notas?\s+d[ee]l?\s+coraz[oó]n\s*(?:son|de|:|es)?\s*(.+?)(?=\s*(?:las?\s+)?(?:con\s+)?(?:y\s+)?notas?\s+de\s+fondo|\s*$)',
            block,
            re.IGNORECASE,
        )
        if m_corazon:
            notas['corazon'] = _parse_notas_list(m_corazon.group(1))
        m_fondo = re.search(
            r'notas?\s+de\s+fondo\s*(?:son|de|:)?\s*(.+?)(?=\s*(?:<|\.\s*[A-ZÁÉÍÓÚ]|\s*\n\s*\n|\s*$))',
            block,
            re.IGNORECASE,
        )
        if m_fondo:
            notas['fondo'] = _parse_notas_list(m_fondo.group(1))

    # 2) English pyramid fallback
    if not notas['salida'] and not notas['corazon'] and not notas['fondo']:
        block_en = re.search(r'top\s+notes?', text, re.IGNORECASE)
        if block_en:
            block = text[block_en.start():]
            m_top = re.search(
                r'top\s+notes?\s*(?:are|:|-)?\s*(.+?)(?=\s*(?:middle|heart)\s+notes?|\s*base\s+notes?|\s*$)',
                block,
                re.IGNORECASE,
            )
            if m_top:
                notas['salida'] = _parse_notas_list(m_top.group(1))
            m_mid = re.search(
                r'(?:middle|heart)\s+notes?\s*(?:are|:|-)?\s*(.+?)(?=\s*base\s+notes?|\s*$)',
                block,
                re.IGNORECASE,
            )
            if m_mid:
                notas['corazon'] = _parse_notas_list(m_mid.group(1))
            m_base = re.search(
                r'base\s+notes?\s*(?:are|:|-)?\s*(.+?)(?=\s*(?:\.\s*[A-Z]|\s*$))',
                block,
                re.IGNORECASE,
            )
            if m_base:
                notas['fondo'] = _parse_notas_list(m_base.group(1))

    # 3) Explicit olfactory family / main accords mention
    if not notas['salida'] and not notas['corazon'] and not notas['fondo']:
        for pat in (
            r'familia\s+olfativa[\s:.-]+(.+?)(?:\.|\n|$)',
            r'notas?\s+principales[\s:.-]+(.+?)(?:\.|\n|$)',
            r'acordes?\s+principales[\s:.-]+(.+?)(?:\.|\n|$)',
            r'(?:olfactory|fragrance)\s+family[\s:.-]+(.+?)(?:\.|\n|$)',
            r'main\s+accords?[\s:.-]+(.+?)(?:\.|\n|$)',
        ):
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                notas['general'].extend(_parse_notas_list(m.group(1)))

    # 4) Word-boundary keyword scan across body + name
    if not any(notas.values()):
        found = []
        norm_combined = _norm_text(f"{text} {nombre}")
        seen = set()
        for _fam, keywords in AROMA_FAMILIES.items():
            for kw in keywords:
                norm_kw = _norm_text(kw)
                if not norm_kw or norm_kw in seen:
                    continue
                if re.search(r'\b' + re.escape(norm_kw) + r'\b', norm_combined):
                    seen.add(norm_kw)
                    found.append(kw)
        if found:
            notas['general'] = found[:12]

    return notas if any(notas.values()) else {}


def _match_signature_family(nombre, linea=''):
    norm = _norm_text(f"{linea} {nombre}")
    if not norm:
        return None
    padded = f" {norm} "
    for tokens, family in FRAGRANCE_SIGNATURES:
        if all(f" {t} " in padded for t in tokens):
            return family
    return None


def infer_aroma_family(nombre='', linea='', aromas=None, body_html=''):
    """
    Determine the dominant olfactory family for a perfume using a 4-tier pipeline:
      1. Structured `aromas` JSON/dict (highest fidelity)
      2. Raw retail `body_html` description
      3. Curated iconic fragrance signature dictionary (designer, niche & Arab houses)
      4. Word-boundary bilingual keyword match on `nombre` + `linea`
    Returns (family_name_or_None, source_tag_or_None).
    """
    # Tier 1: structured aromas JSON/dict
    notas_dict = None
    if isinstance(aromas, dict):
        notas_dict = aromas
    elif isinstance(aromas, str) and aromas.strip():
        try:
            parsed = json.loads(aromas)
            if isinstance(parsed, dict):
                notas_dict = parsed
        except Exception:
            notas_dict = None

    if notas_dict:
        fams = _classify_family(notas_dict)
        if fams:
            return fams[0], 'aromas'

    # Tier 2: raw retail HTML description
    if body_html and str(body_html).strip():
        extracted = extract_notes_from_html(body_html, nombre='')
        if extracted:
            fams = _classify_family(extracted)
            if fams:
                return fams[0], 'body_html'
        text = re.sub(r'<[^>]+>', ' ', str(body_html))
        scores = _score_families_from_text(text, weight=1.0)
        if scores:
            best = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            return best, 'body_html'

    # Tier 3: curated signature perfume dictionary
    sig_fam = _match_signature_family(nombre, linea)
    if sig_fam:
        return sig_fam, 'signature'

    # Tier 4: descriptive keywords in product name/line (strict word boundaries)
    scores = _score_families_from_text(f"{nombre} {linea}", weight=1.0)
    if scores:
        best = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        return best, 'name_keywords'

    return None, None


_ONLINE_RETAIL_BASES = (
    'https://cosmetic.cl',
    'https://multimarcasperfumes.cl',
    'https://silkperfumes.cl',
)


def _clean_search_query(nombre, linea=''):
    raw = f"{linea} {nombre}" if linea and linea.lower() not in (nombre or '').lower() else (nombre or '')
    cleaned = re.sub(
        r'\b(perfume|edp|edt|parfum|extrait|cologne|eau\s+de\s+\w+|ml|oz|tester|set|estuche|hombre|mujer|unisex|para|de|el|la)\b',
        ' ',
        raw,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r'\b\d+(?:\.\d+)?\b', ' ', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    tokens = cleaned.split()[:5]
    return ' '.join(tokens)


def lookup_online_fragrance_info(nombre, linea='', timeout=4):
    """
    Query public Shopify search/suggest endpoints of Chilean retail perfumery stores
    for a product description and infer olfactory notes + family.
    Returns (family_or_None, notas_dict_or_None).
    """
    query = _clean_search_query(nombre, linea)
    if len(query) < 3:
        return None, None

    norm_target_tokens = set(_norm_text(query).split())
    if not norm_target_tokens:
        return None, None

    q_enc = urllib.parse.quote_plus(query)
    headers = {'User-Agent': 'SiyashCatalogBot/1.0 (+https://siyash.cl)'}

    for base in _ONLINE_RETAIL_BASES:
        url = f"{base}/search/suggest.json?q={q_enc}&resources[type]=product&resources[limit]=3"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read(262144).decode('utf-8', errors='replace'))
        except Exception:
            continue

        products = (
            data.get('resources', {})
            .get('results', {})
            .get('products', [])
        )
        for item in products:
            title = item.get('title') or ''
            body = item.get('body') or ''
            title_tokens = set(_norm_text(title).split())
            overlap = len(norm_target_tokens & title_tokens) / max(1, len(norm_target_tokens))
            if overlap < 0.5:
                continue
            if body:
                notas = extract_notes_from_html(body, nombre='')
                fam, _src = infer_aroma_family(nombre=title, linea=linea, aromas=notas or None, body_html=body)
                if fam:
                    return fam, (notas or None)
    return None, None


def _extract_aromas_for_table(db, table='cosmetic_products'):
    if table not in ('cosmetic_products', 'multimarca_products', 'silk_products'):
        return 0
    cur = db.cursor(dictionary=True)
    try:
        cur.execute(
            f"SELECT sku, body_html, nombre FROM {table} WHERE body_html IS NOT NULL AND body_html != '' AND (aromas IS NULL OR aromas = '')"
        )
        rows = cur.fetchall() or []
        extracted = 0
        for r in rows:
            notas = extract_notes_from_html(r.get('body_html'), r.get('nombre') or '')
            if notas:
                cur.execute(
                    f"UPDATE {table} SET aromas = %s WHERE sku = %s",
                    [json.dumps(notas, ensure_ascii=False), r['sku']],
                )
                extracted += 1
        return extracted
    finally:
        cur.close()


def backfill_missing_aroma_families(db, online_lookup=False, online_limit=50, max_online_seconds=45):
    """
    Populate missing `products.aroma_family` (NULL or empty) without overwriting existing values.
    Optionally queries public retail Shopify catalogs for remaining products when `online_lookup=True`.
    """
    cur = db.cursor(dictionary=True)
    by_source = {
        'aromas': 0,
        'body_html': 0,
        'signature': 0,
        'name_keywords': 0,
        'online': 0,
    }
    try:
        # First make sure any new body_html in retail tables has aromas extracted
        for tbl in ('cosmetic_products', 'multimarca_products', 'silk_products'):
            try:
                _extract_aromas_for_table(db, tbl)
            except Exception:
                pass

        cur.execute('''
            SELECT
                p.sku, p.nombre, p.linea, p.aromas, p.is_active, p.stock,
                cp.aromas AS cp_aromas, cp.body_html AS cp_html,
                mp.aromas AS mp_aromas, mp.body_html AS mp_html,
                sp.aromas AS sp_aromas, sp.body_html AS sp_html
            FROM products p
            LEFT JOIN cosmetic_products cp ON cp.sku = p.sku
            LEFT JOIN multimarca_matches mmk ON mmk.sku_wholesale = p.sku
            LEFT JOIN multimarca_products mp ON mp.sku = mmk.sku_mm
            LEFT JOIN silk_matches smk ON smk.sku_wholesale = p.sku
            LEFT JOIN silk_products sp ON sp.sku = smk.sku_silk
            WHERE p.aroma_family IS NULL OR TRIM(p.aroma_family) = ''
            ORDER BY (p.is_active = 1 AND COALESCE(p.stock, 0) > 0) DESC, p.linea, p.nombre
        ''')
        rows = cur.fetchall() or []

        checked = len(rows)
        updated = 0
        still_missing = []

        for r in rows:
            aromas_src = r.get('aromas') or r.get('cp_aromas') or r.get('mp_aromas') or r.get('sp_aromas')
            body_html = r.get('cp_html') or r.get('mp_html') or r.get('sp_html') or ''
            fam, source = infer_aroma_family(
                nombre=r.get('nombre') or '',
                linea=r.get('linea') or '',
                aromas=aromas_src,
                body_html=body_html,
            )
            if fam:
                if not r.get('aromas') and aromas_src:
                    cur.execute(
                        "UPDATE products SET aroma_family = %s, aromas = %s WHERE sku = %s AND (aroma_family IS NULL OR TRIM(aroma_family) = '')",
                        [fam, aromas_src, r['sku']],
                    )
                else:
                    cur.execute(
                        "UPDATE products SET aroma_family = %s WHERE sku = %s AND (aroma_family IS NULL OR TRIM(aroma_family) = '')",
                        [fam, r['sku']],
                    )
                updated += 1
                by_source[source] = by_source.get(source, 0) + 1
            else:
                still_missing.append(r)

        if online_lookup and still_missing:
            remaining_after_online = []
            looked_up = 0
            deadline = time.monotonic() + max_online_seconds
            for r in still_missing:
                if looked_up >= online_limit or time.monotonic() >= deadline:
                    remaining_after_online.append(r)
                    continue
                looked_up += 1
                fam, notas = lookup_online_fragrance_info(r.get('nombre') or '', r.get('linea') or '')
                if fam:
                    if notas and not r.get('aromas'):
                        cur.execute(
                            "UPDATE products SET aroma_family = %s, aromas = %s WHERE sku = %s AND (aroma_family IS NULL OR TRIM(aroma_family) = '')",
                            [fam, json.dumps(notas, ensure_ascii=False), r['sku']],
                        )
                    else:
                        cur.execute(
                            "UPDATE products SET aroma_family = %s WHERE sku = %s AND (aroma_family IS NULL OR TRIM(aroma_family) = '')",
                            [fam, r['sku']],
                        )
                    updated += 1
                    by_source['online'] += 1
                else:
                    remaining_after_online.append(r)
            still_missing = remaining_after_online

        db.commit()
        return {
            'checked': checked,
            'updated': updated,
            'remaining': len(still_missing),
            'by_source': by_source,
        }
    finally:
        cur.close()
