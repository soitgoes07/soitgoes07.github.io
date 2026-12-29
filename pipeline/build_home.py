"""Builds site/index.html from the template, the approved facts and the "My work" switches.

A number in a "My work" summary is a slot filled from a pipeline output file (see slots.py).

Run: python -m pipeline.build_home
"""
import json
import re
from html import escape
from pathlib import Path

from pipeline import slots

HERE = Path(__file__).resolve().parent
SITE = HERE.parent / "site"
TEMPLATE = HERE / "templates" / "home.html"
SECTIONS = HERE / "home_sections.json"
FACTS = SITE / "content" / "facts.json"


class BuildError(Exception):
    pass


def load_facts():
    return {f["id"]: f for f in json.loads(FACTS.read_text())["facts"]}


def load_sections():
    return json.loads(SECTIONS.read_text())


def build(facts=None, sections=None, site=SITE):
    facts = load_facts() if facts is None else facts
    sections = load_sections() if sections is None else sections
    for fact in facts.values():
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fact.get("approved", "")):
            raise BuildError(f"{fact['id']} has no approval date")

    def fill(match):
        fact_id, field = match.groups()
        value = escape(facts[fact_id][field], quote=False)
        # The label holds no number. Numbers are marked so the tests can trace each one.
        return value if field == "label" else f'<span data-fact="{fact_id}">{value}</span>'

    page = re.sub(r"\{\{(\w+)\.(\w+)\}\}", fill, TEMPLATE.read_text())
    return slots.add_contacts(page.replace("{{my_work}}", my_work(sections, site)))


def my_work(sections, site):
    """The sections switched on, or nothing at all (no heading either) if every one is off."""
    parts = []
    for s in sections:
        if not s["on"]:
            continue
        for field in ("page", "summary", "link_text"):
            if not s.get(field):
                raise BuildError(f"section {s['id']} is on but has no {field}")
        if not (site / s["page"]).is_file():
            raise BuildError(f"section {s['id']} is on but {s['page']} doesn't exist")
        parts.append(f"""\
        <article class="work work-{s['id']}">
          <h3>{escape(s['heading'])}</h3>
          <p>{slots.fill(escape(s['summary'], quote=False), slots.load() if '{{' in s['summary'] else {})}</p>
          <p><a href="{escape(s['page'])}">{escape(s['link_text'], quote=False)}</a></p>{also(s, site)}
        </article>
""")
    if not parts:
        return ""
    return ('    <section>\n      <h2>My work</h2>\n      <div class="work-list">\n'
            + "".join(parts) + "      </div>\n    </section>\n")


def also(s, site):
    """A second study in the same section, if it has one."""
    if "also" not in s:
        return ""
    more = s["also"]
    if not (site / more["page"]).is_file():
        raise BuildError(f"section {s['id']} also links to {more['page']}, which doesn't exist")
    return (f'\n          <p>{escape(more["text"], quote=False)} '
            f'<a href="{escape(more["page"])}">{escape(more["link_text"], quote=False)}</a></p>')


if __name__ == "__main__":
    (SITE / "index.html").write_text(build())
    print("Wrote site/index.html")
