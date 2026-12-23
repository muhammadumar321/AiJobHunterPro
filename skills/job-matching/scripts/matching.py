"""Read a resume, score listings against it, and apply the search filters.

  python matching.py my-resume.docx      # shows the skills it can see
"""
import re
import shutil
import subprocess
import sys
import zipfile
from html import unescape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "currency-conversion/scripts"))
import currency  # noqa: E402

# name or name=alias/alias
SKILLS = """python|javascript=js|typescript=ts|java|c++|c#=.net/dotnet|golang=go lang|rust|ruby=ruby on rails/rails|php=laravel|swift=ios development|kotlin|scala|sql|nosql|html=html5|css=css3/tailwind|react=react.js/reactjs|angular|vue=vue.js/vuejs|next.js=nextjs|node.js=nodejs/node|express|django|flask|fastapi|spring=spring boot|graphql|rest api=rest apis/restful|microservices|postgresql=postgres|mysql|mongodb|redis|elasticsearch|kafka|rabbitmq|aws=amazon web services|azure|gcp=google cloud|docker|kubernetes=k8s|terraform|ansible|linux|ci/cd=continuous integration/github actions/jenkins|git=github/gitlab|testing=unit testing/pytest/jest|selenium=cypress/playwright|machine learning=ml|deep learning=pytorch/tensorflow|llm=llms/large language models/generative ai|nlp=natural language processing|data analysis=data analytics|data engineering=etl/data pipelines|pandas=numpy|spark=pyspark|airflow|dbt|snowflake=bigquery/redshift|tableau|power bi=powerbi|excel=spreadsheets/google sheets|statistics|security=cybersecurity/infosec|networking|devops|sre=site reliability|agile=scrum|jira=confluence|project management=pmp|product management=product roadmap|figma|ui design=user interface|ux design=user experience/ux research|photoshop=adobe creative suite/illustrator|video editing=premiere pro/after effects|seo=search engine optimization|sem=google ads/ppc/paid search|social media|content marketing=content strategy|copywriting|email marketing=mailchimp/klaviyo|google analytics=ga4|hubspot|salesforce|crm|b2b sales=saas sales|lead generation=prospecting|account management=key accounts|customer success|customer support=customer service|zendesk=intercom/freshdesk|live chat|technical support=help desk|accounting=bookkeeping|quickbooks=xero|financial analysis=financial modeling|payroll|tax|audit=auditing|recruiting=recruitment/talent acquisition|human resources=hr|data entry|virtual assistant=administrative support|scheduling=calendar management|technical writing=documentation|translation=localization|teaching=tutoring|curriculum=instructional design|legal=contract review/paralegal|compliance=gdpr|supply chain=logistics|operations|shopify=e-commerce/ecommerce|wordpress"""


def _rx(words):
    return re.compile(r"(?<![\w+#.])(?:" + "|".join(re.escape(w) for w in words) + r")(?![\w+#]|\.\w)", re.I)


VOCAB = {}
for item in SKILLS.split("|"):
    name, _, alias = item.partition("=")  # "/" separates aliases, so only names may contain it
    words = [name] + ([a for a in alias.split("/") if a])
    VOCAB[name] = (words, _rx(words))
SAME = {"dev": "engineer", "developer": "engineer", "engineering": "engineer", "programmer": "engineer",
        "swe": "engineer", "development": "engineer", "fullstack": "full", "ml": "machine",
        "designer": "design", "writer": "writing", "marketer": "marketing", "analytics": "analyst"}
NOISE = set("senior sr junior jr lead principal staff mid level i ii iii remote the a an and of for in to m w d f x stack end".split())


def read_resume(path):
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".docx":
        with zipfile.ZipFile(p) as z:
            xml = z.read("word/document.xml").decode("utf8")
        return unescape(re.sub(r"<[^>]+>", "", re.sub(r"</w:p>|<w:br/>|<w:tab/>", "\n", xml)))
    if ext == ".pdf":
        if shutil.which("pdftotext"):
            return subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, text=True,
                                  check=True).stdout
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ValueError("To read a PDF resume, run: pip install pypdf. Or save it as .docx or .txt") from None
        return "\n".join(pg.extract_text() or "" for pg in PdfReader(str(p)).pages)
    if ext in (".txt", ".md"):
        return p.read_text(encoding="utf8", errors="replace")
    raise ValueError("Resume must be .docx, .pdf, .txt or .md")


def skills_in(text, extra=()):
    low = (text or "").lower()
    # the plain "in" test is a fast first pass before the exact one
    found = {n for n, (ws, rx) in VOCAB.items() if any(w in low for w in ws) and rx.search(low)}
    return found | {e.lower() for e in extra if e.strip() and _rx([e.strip()]).search(text or "")}


def words(s):
    w = re.findall(r"[a-z+#.]+", s.lower().replace("full-stack", "full").replace("front-end", "front")
                   .replace("back-end", "back").replace("frontend", "front").replace("backend", "back"))
    return {SAME.get(x.strip("."), x.strip(".")) for x in w} - NOISE - {""}


def score(job, roles, have, extra=()):
    """0-100: half for how well the title fits a wanted role, half for the job's skills found in the resume."""
    title = words(job["title"])
    fit = max((len(words(r) & title) / len(words(r)) for r in roles if words(r)), default=0)
    want = skills_in(" ".join([job["title"], *job["tags"], job["text"]]), extra)
    hit = want & have
    cover = len(hit) / max(len(want), 4)  # few listed skills cannot give full marks
    return {"score": round(50 * fit + 50 * cover), "title_fit": round(fit, 2),
            "matched": sorted(hit), "missing": sorted(want - have)}


def passes(r, f, rates):
    """The search filters. r is a result row. dashboard.html repeats these rules in passes()."""
    if r["score"] < f.get("min_score", 0) or (f.get("sources") and r["source"] not in f["sources"]):
        return False
    if f.get("workplace") and r["workplace"] not in f["workplace"]:
        return False
    if f.get("types") and not set(f["types"]) & set(r["types"] or ["full"]):  # not stated counts as full time
        return False
    lo, hi = f.get("posted_from"), f.get("posted_to")
    if (lo or hi) and not r["posted"]:
        return False
    if (lo and r["posted"] < lo) or (hi and r["posted"] > hi):
        return False
    if f.get("countries") and not set(f["countries"]) & set(r["countries"]):
        if r["worldwide"]:
            if not f.get("worldwide", True):
                return False
        elif r["countries"] or not f.get("unknown_location"):
            return False
    if f.get("city") and f["city"].lower() not in r["location"].lower():
        return False
    if f.get("salary_min") or f.get("salary_max"):
        s = r["salary"]
        if not s:
            return bool(f.get("unknown_salary"))
        a, b = (currency.convert(x, s["currency"], f["currency"], rates) if rates else None for x in currency.yearly(s))
        if a is None and b is None:
            return bool(f.get("unknown_salary"))
        a, b = (b if a is None else a), (a if b is None else b)
        if f.get("salary_min") and b < f["salary_min"] or f.get("salary_max") and a > f["salary_max"]:
            return False
    return True


def dedupe(rows):
    """Same title and company on several sites -> one row, keeping the one with a salary."""
    best = {}
    for r in sorted(rows, key=lambda r: (r["salary"] is None, -r["score"])):
        k = (r["title"].lower(), r["company"].lower())
        if k not in best:
            best[k] = r
        elif r["source"] != best[k]["source"]:
            best[k].setdefault("also", [])
            if r["source"] not in [x["source"] for x in best[k]["also"]]:
                best[k]["also"].append({"source": r["source"], "url": r["url"]})
    return sorted(best.values(), key=lambda r: (-r["score"], -(r["posted"] or 0)))


if __name__ == "__main__":
    print("Skills found:", ", ".join(sorted(skills_in(read_resume(sys.argv[1])))))
