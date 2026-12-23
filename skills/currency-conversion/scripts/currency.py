"""Read salaries in any currency and period, and convert them to a yearly figure in another.

  python currency.py 5000 EUR USD --period monthly
"""
import argparse
import json
import re
import sys
import urllib.request

RATES_URL = "https://open.er-api.com/v6/latest/USD"  # no key; refreshed daily; link back required
# Full-time assumptions used to compare pay periods.
PER_YEAR = {"hourly": 2080, "daily": 260, "weekly": 52, "fortnightly": 26, "monthly": 12, "annual": 1}
PERIOD_WORDS = [
    ("hourly", r"hour|hourly|hr|/\s?h\b"), ("daily", r"day|daily"), ("fortnightly", r"fortnight|bi-?weekly"),
    ("weekly", r"week|weekly|wk"), ("monthly", r"month|monthly|mo\b"),
    ("annual", r"year|yearly|annual|annually|annum|yr|p\.?a\b"),
]
SYMBOLS = [("US$", "USD"), ("CA$", "CAD"), ("C$", "CAD"), ("AU$", "AUD"), ("A$", "AUD"), ("NZ$", "NZD"),
           ("S$", "SGD"), ("HK$", "HKD"), ("R$", "BRL"), ("MX$", "MXN"), ("€", "EUR"), ("£", "GBP"),
           ("₹", "INR"), ("₨", "PKR"), ("¥", "JPY"), ("₪", "ILS"), ("₱", "PHP"), ("zł", "PLN"),
           ("₴", "UAH"), ("₺", "TRY"), ("₩", "KRW"), ("₦", "NGN"), ("฿", "THB"), ("₫", "VND"), ("$", "USD")]
CODES = ("USD EUR GBP CAD AUD NZD CHF SEK NOK DKK PLN CZK HUF RON BGN INR PKR BDT LKR NPR AED SAR QAR KWD "
         "BHD OMR EGP ILS TRY ZAR NGN KES GHS BRL MXN ARS CLP COP PEN SGD HKD MYR THB IDR PHP VND JPY KRW "
         "CNY TWD UAH").split()


def norm_period(p):
    p = (p or "").lower().strip()
    if not p:
        return None
    for name, rx in PERIOD_WORDS:
        if p == name or re.search(rf"(?:{rx})", p):
            return name
    return None


def parse_rates(raw):
    d = json.loads(raw)
    if d.get("result") != "success" or not d.get("rates"):
        raise ValueError("exchange rate service returned no rates")
    return {"base": d["base_code"], "rates": d["rates"], "updated": d.get("time_last_update_unix"),
            "next": d.get("time_next_update_unix")}


def convert(amount, src, dst, rates):
    r = rates["rates"]
    if amount is None or src not in r or dst not in r:
        return None
    return amount / r[src] * r[dst]


def parse_text(text):
    """Salary written as prose, such as '$120k - $160k' -> dict, or None. Guesses are listed."""
    t = (text or "").strip()
    if not re.search(r"\d", t):
        return None
    guesses, cur = [], None
    m = re.search(r"\b(" + "|".join(CODES) + r")\b", t.upper())
    if m:
        cur = m[1]
    else:
        for s, code in SYMBOLS:
            if s in t:
                cur = code
                if s == "$":
                    guesses.append("'$' read as US dollars")
                break
    if not cur:
        return None
    nums = []
    for n, k in re.findall(r"(\d[\d,.  ]*)\s*([kKmM]?)\b", t):
        n = re.sub(r"[  ]", "", n).strip(".,")
        n = re.sub(r"[.,](?=\d{3}(?:\D|$))", "", n).replace(",", ".")
        try:
            nums.append((float(n), k.lower()))
        except ValueError:
            pass
    nums = nums[:2]
    if not nums:
        return None
    # '120-160k': the k belongs to both
    if len(nums) == 2 and nums[1][1] and not nums[0][1] and nums[0][0] < 1000:
        nums[0] = (nums[0][0], nums[1][1])
    vals = [n * {"k": 1e3, "m": 1e6}.get(k, 1) for n, k in nums]
    period = norm_period(t)
    if not period:
        period = "hourly" if max(vals) < 300 else "monthly" if max(vals) < 12000 and cur in (
            "USD", "EUR", "GBP", "CAD", "AUD") else "annual"
        guesses.append(f"pay period not stated, read as {period}")
    if re.search(r"\bOTE\b", t):
        guesses.append("listed as OTE, so it includes target bonus")
    lo, hi = vals[0], vals[-1]
    if len(vals) == 1:
        if re.search(r"up to|max", t, re.I):
            lo = None
        elif re.search(r"from|\+|at least", t, re.I):
            hi = None
    elif hi < lo:
        lo, hi = hi, lo
    return {"min": lo, "max": hi, "currency": cur, "period": period, "guesses": guesses}


def yearly(sal):
    """-> (min, max) per year in the listing's own currency."""
    f = PER_YEAR[sal.get("period") or "annual"]
    return tuple(None if v is None else v * f for v in (sal.get("min"), sal.get("max")))


def plausible(sal, rates):
    v = [convert(x, sal["currency"], "USD", rates) for x in yearly(sal)]
    v = [x for x in v if x is not None]
    return bool(v) and min(v) >= 1000 and max(v) <= 2_000_000


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("amount", type=float)
    a.add_argument("source")
    a.add_argument("target")
    a.add_argument("--period", default="annual", choices=PER_YEAR)
    x = a.parse_args()
    req = urllib.request.Request(RATES_URL, headers={"User-Agent": "remote-job-agent/0.1"})
    rates = parse_rates(urllib.request.urlopen(req, timeout=30).read())
    out = convert(x.amount * PER_YEAR[x.period], x.source.upper(), x.target.upper(), rates)
    if out is None:
        sys.exit("Unknown currency code")
    print(f"{out:,.2f} {x.target.upper()} per year (rates by https://www.exchangerate-api.com)")
