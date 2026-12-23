"""Work out which countries a free-text job location covers."""
import re

COUNTRIES = dict(p.split(":") for p in """AF:Afghanistan|AL:Albania|DZ:Algeria|AD:Andorra|AO:Angola|AR:Argentina|AM:Armenia|AU:Australia|AT:Austria|AZ:Azerbaijan|BS:Bahamas|BH:Bahrain|BD:Bangladesh|BB:Barbados|BY:Belarus|BE:Belgium|BZ:Belize|BJ:Benin|BT:Bhutan|BO:Bolivia|BA:Bosnia and Herzegovina|BW:Botswana|BR:Brazil|BN:Brunei|BG:Bulgaria|BF:Burkina Faso|BI:Burundi|KH:Cambodia|CM:Cameroon|CA:Canada|CV:Cape Verde|TD:Chad|CL:Chile|CN:China|CO:Colombia|CG:Congo|CR:Costa Rica|CI:Ivory Coast|HR:Croatia|CU:Cuba|CY:Cyprus|CZ:Czechia|DK:Denmark|DO:Dominican Republic|EC:Ecuador|EG:Egypt|SV:El Salvador|EE:Estonia|ET:Ethiopia|FJ:Fiji|FI:Finland|FR:France|GA:Gabon|GM:Gambia|GE:Georgia|DE:Germany|GH:Ghana|GR:Greece|GT:Guatemala|GN:Guinea|GY:Guyana|HT:Haiti|HN:Honduras|HK:Hong Kong|HU:Hungary|IS:Iceland|IN:India|ID:Indonesia|IR:Iran|IQ:Iraq|IE:Ireland|IL:Israel|IT:Italy|JM:Jamaica|JP:Japan|JO:Jordan|KZ:Kazakhstan|KE:Kenya|KW:Kuwait|KG:Kyrgyzstan|LA:Laos|LV:Latvia|LB:Lebanon|LS:Lesotho|LR:Liberia|LY:Libya|LI:Liechtenstein|LT:Lithuania|LU:Luxembourg|MO:Macao|MG:Madagascar|MW:Malawi|MY:Malaysia|MV:Maldives|ML:Mali|MT:Malta|MR:Mauritania|MU:Mauritius|MX:Mexico|MD:Moldova|MC:Monaco|MN:Mongolia|ME:Montenegro|MA:Morocco|MZ:Mozambique|MM:Myanmar|NA:Namibia|NP:Nepal|NL:Netherlands|NZ:New Zealand|NI:Nicaragua|NE:Niger|NG:Nigeria|MK:North Macedonia|NO:Norway|OM:Oman|PK:Pakistan|PS:Palestine|PA:Panama|PY:Paraguay|PE:Peru|PH:Philippines|PL:Poland|PT:Portugal|PR:Puerto Rico|QA:Qatar|RO:Romania|RU:Russia|RW:Rwanda|SA:Saudi Arabia|SN:Senegal|RS:Serbia|SC:Seychelles|SL:Sierra Leone|SG:Singapore|SK:Slovakia|SI:Slovenia|SO:Somalia|ZA:South Africa|KR:South Korea|SS:South Sudan|ES:Spain|LK:Sri Lanka|SD:Sudan|SR:Suriname|SE:Sweden|CH:Switzerland|SY:Syria|TW:Taiwan|TJ:Tajikistan|TZ:Tanzania|TH:Thailand|TG:Togo|TT:Trinidad and Tobago|TN:Tunisia|TR:Turkey|TM:Turkmenistan|UG:Uganda|UA:Ukraine|AE:United Arab Emirates|GB:United Kingdom|US:United States|UY:Uruguay|UZ:Uzbekistan|VE:Venezuela|VN:Vietnam|YE:Yemen|ZM:Zambia|ZW:Zimbabwe""".split("|"))
ALIAS = {"england": "GB", "scotland": "GB", "wales": "GB", "great britain": "GB", "northern ireland": "GB",
         "czech republic": "CZ", "deutschland": "DE", "nederland": "NL", "österreich": "AT", "schweiz": "CH", "españa": "ES", "italia": "IT", "türkiye": "TR", "turkiye": "TR", "korea": "KR",
         "the netherlands": "NL", "united states of america": "US", "viet nam": "VN", "russian federation": "RU", "u.s.": "US", "u.k.": "GB"}
CODES = {"US": "US", "USA": "US", "UK": "GB", "GB": "GB", "UAE": "AE", "KSA": "SA"}  # upper case only
EU = "AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split()
EUROPE = EU + "GB CH NO IS LI AL BA RS ME MK MD UA AD MC".split()
MIDEAST = "AE SA QA KW BH OM IL JO LB IQ TR EG YE".split()
AFRICA = "DZ AO BJ BW BF BI CM CV TD CG CI EG ET GA GM GH GN KE LS LR LY MG MW ML MR MU MA MZ NA NE NG RW SN SC SL SO ZA SS SD TZ TG TN UG ZM ZW".split()
LATAM = "AR BO BR CL CO CR CU DO EC SV GT HN MX NI PA PY PE PR UY VE".split()
APAC = "AU BD BT BN KH CN FJ HK IN ID JP KR LA MO MY MV MN MM NP NZ PK PH SG LK TW TH VN".split()
ASIA = [c for c in APAC if c not in ("AU", "NZ", "FJ")] + "KZ KG TJ TM UZ AF".split()
REGIONS = {"european union": EU, "europe": EUROPE, "emea": EUROPE + MIDEAST + AFRICA, "middle east": MIDEAST,
           "africa": AFRICA, "latam": LATAM, "latin america": LATAM, "south america": "AR BO BR CL CO EC GY PY PE SR UY VE".split(),
           "north america": ["US", "CA", "MX"], "northern america": ["US", "CA"], "americas": ["US", "CA"] + LATAM, "apac": APAC,
           "asia pacific": APAC, "asia-pacific": APAC, "asia": ASIA, "oceania": ["AU", "NZ", "FJ"],
           "dach": ["DE", "AT", "CH"], "nordics": ["SE", "NO", "DK", "FI", "IS"], "benelux": ["BE", "NL", "LU"]}
CITIES = {k: cc for cc, ks in {
    "DE": "berlin munich münchen hamburg frankfurt cologne köln stuttgart düsseldorf dusseldorf leipzig dresden hannover nuremberg nürnberg bremen bonn karlsruhe mannheim essen dortmund",
    "GB": "london manchester edinburgh bristol birmingham leeds glasgow", "FR": "paris lyon toulouse", "NL": "amsterdam rotterdam utrecht",
    "ES": "madrid barcelona valencia", "PT": "lisbon porto", "IT": "milan rome", "AT": "vienna wien", "CH": "zurich zürich geneva basel",
    "IE": "dublin", "PL": "warsaw krakow kraków wroclaw", "SE": "stockholm", "DK": "copenhagen", "NO": "oslo", "FI": "helsinki", "CZ": "prague",
    "RO": "bucharest", "HU": "budapest", "CA": "toronto vancouver montreal ottawa calgary",
    "US": "san\xa0francisco new\xa0york los\xa0angeles seattle austin boston chicago denver atlanta miami dallas houston philadelphia san\xa0diego",
    "AU": "sydney melbourne brisbane perth", "IN": "bangalore bengaluru mumbai delhi hyderabad pune chennai", "PK": "karachi lahore islamabad",
    "AE": "dubai abu\xa0dhabi", "SA": "riyadh jeddah", "JP": "tokyo", "BR": "são\xa0paulo", "MX": "mexico\xa0city", "IL": "tel\xa0aviv", "TR": "istanbul",
    "PH": "manila", "KE": "nairobi", "NG": "lagos", "EG": "cairo", "ZA": "cape\xa0town johannesburg"}.items()
    for k in (w.replace("\xa0", " ") for w in ks.split(" "))}
STATES = "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC"
STATE_NAMES = re.compile(r"\b(?:Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming)\b", re.I)
US_SHORT = re.compile(r"\b(?:NYC|SF|CHI|SEA|AMER)\b")
WORLD = re.compile(r"\b(worldwide|anywhere|global(ly)?|international|all countries|all locations)\b", re.I)


def locate(text):
    """-> (sorted country codes, worldwide?). ([], False) means the listing did not say."""
    t = (text or "").strip()
    low, out = t.lower(), set()
    has = lambda w: re.search(rf"(?<!\w){re.escape(w)}(?!\w)", low)
    for code, name in COUNTRIES.items():
        if has(name.lower()):
            out.add(code)
    for table in (ALIAS, CITIES):
        out.update(c for w, c in table.items() if has(w))
    for r, cs in REGIONS.items():
        if has(r):
            out.update(cs)
    for w, c in CODES.items():
        if re.search(rf"\b{w}\b", t):
            out.add(c)
    if re.search(r"\bEU\b", t):
        out.update(EU)
    if re.search(rf",\s*(?:{STATES.replace(' ', '|')})\b", t):
        out.add("US")
        out.discard("GE")
    if not out and (STATE_NAMES.search(t) or US_SHORT.search(t)):
        out.add("US")
    return sorted(out), bool(WORLD.search(t)) and not out


def country_code(s):
    s = s.strip()
    if s.upper() in COUNTRIES:
        return s.upper()
    if s.upper() in CODES:
        return CODES[s.upper()]
    for c, n in COUNTRIES.items():
        if n.lower() == s.lower():
            return c
    return ALIAS.get(s.lower())
