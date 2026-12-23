---
name: currency-conversion
description: Read a salary in any currency and pay period and convert it to a yearly amount in another currency with current rates. Use when pay needs to be compared.
---
# Currency conversion

    python scripts/currency.py 5000 EUR USD --period monthly

- Rates come from the open ExchangeRate-API feed. It needs no key and changes once a day, so these are daily rates, not live market prices. Any page that shows them must link to https://www.exchangerate-api.com.
- `parse_text` reads salaries written as text. Everything it had to assume is listed in `guesses` and must be shown to the person.
- Yearly figures assume full time: 2,080 hours, 260 days, 52 weeks or 12 months.
