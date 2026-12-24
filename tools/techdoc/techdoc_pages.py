"""Page builders of the techdoc site, one function per page.

Each takes the collected model and returns the HTML body; ``site_pages``
frames them and names the files.
"""

from __future__ import annotations

from techdoc_html import Raw, code, join, link, render_page, table, tag
from techdoc_repo import source_url  # links to GitHub


def slug(path: str) -> str:
    """File name of a module page. Args: source path. Returns: name."""
    return path.replace("/", "__") + ".html"


def source_link(model: dict, path: str) -> Raw:
    """Link to the source on GitHub. Args: model; path. Returns: HTML."""
    return link(source_url(model["commit"], path), code(path))


def documented(entry: dict) -> list:
    """Heading and text of one function. Args: entry. Returns: parts."""
    title = tag("h3", code(entry["name"] + entry["signature"]), id=entry["name"])
    return [title, tag("pre", entry["doc"] or "(no description)")]


def index_body(model: dict) -> Raw:
    """Start page. Args: model. Returns: HTML."""
    sections = [
        ("python.html", "Python modules", len(model["python"])),
        ("javascript.html", "JavaScript modules", len(model["javascript"])),
        ("api.html", "HTTP routes", len(model["routes"])),
        ("settings.html", "RELIEF_* settings", len(model["settings"])),
        ("compose.html", "Compose files", len(model["compose"])),
        ("ci.html", "CI workflows", len(model["workflows"])),
    ]
    # Each row links one page and says how much it holds.
    contents = table(
        ["Page", "Entries"], [[link(page, title), n] for page, title, n in sections]
    )
    handwritten = tag(
        "ul",
        *(tag("li", source_link(model, path)) for path in model["documents"]),
    )
    intro = tag(
        "p",
        "Generated from the sources, without hand editing. The guides are written "
        "by hand and live in the repository:",
    )
    return join([intro, handwritten, tag("h2", "Contents"), contents])


def python_body(model: dict) -> Raw:
    """List of the Python modules. Args: model. Returns: HTML."""
    rows = [
        [link("python/" + slug(m["path"]), code(m["path"])), m["purpose"]]
        for m in model["python"]
    ]
    return table(["Module", "Purpose"], rows)


def python_module_body(model: dict, module: dict) -> Raw:
    """Page of one Python module. Args: model; module. Returns: HTML."""
    parts = [
        tag("p", "Source: ", source_link(model, module["path"])),
        tag("pre", module["doc"] or "(no module description)"),
    ]
    # One section per function or class.
    for entry in module["functions"]:
        parts += documented(entry)
    return join(parts)


def javascript_section(model: dict, module: dict) -> list:
    """Section of one JavaScript module. Args: model; module. Returns: parts."""
    rows = [
        [
            code(f["name"] + f["signature"]),
            "exported" if f["exported"] else "internal",
            f["doc"],
        ]
        for f in module["functions"]
    ]
    imports = ", ".join(module["imports"]) or "nothing"
    # Heading, facts, then the function table when there is one.
    return [
        tag("h2", module["path"], id=module["path"]),
        tag("p", module["purpose"]),
        tag("p", "Source: ", source_link(model, module["path"])),
        tag("p", "Imports: ", imports, css="soft"),
        table(["Function", "Scope", "Description"], rows) if rows else "",
    ]


def javascript_body(model: dict) -> Raw:
    """All JavaScript modules on one page. Args: model. Returns: HTML."""
    modules = model["javascript"]
    # A list of the modules first, one section each below.
    contents = tag(
        "ul",
        *(tag("li", link("#" + m["path"], code(m["path"]))) for m in modules),
    )
    sections = [part for m in modules for part in javascript_section(model, m)]
    return join([contents, *sections])


def handler_link(route: dict) -> Raw:
    """Link to the handler on its module page. Args: route. Returns: HTML."""
    page = "python/" + slug(route["module"])
    return link(f"{page}#{route['handler']}", code(route["handler"]))


def api_body(model: dict) -> Raw:
    """The HTTP routes. Args: model. Returns: HTML."""
    rows = [
        [
            code(f"{r['method']} {r['address']}"),
            r["doc"].split("\n")[0],
            handler_link(r),
        ]
        for r in model["routes"]
    ]
    # The formats are described by hand in docs/api.md.
    note = tag(
        "p",
        "Static files are served below ",
        code("/static"),
        ". Request and answer formats: ",
        source_link(model, "docs/api.md"),
    )
    return join([note, table(["Route", "Purpose", "Handler"], rows)])


def compose_only_variables(model: dict) -> list[tuple[str, str]]:
    """Variables that only compose files read. Args: model. Returns: pairs."""
    named = {s["name"] for s in model["settings"]}
    found = {
        (name, default)
        for file in model["compose"]
        for name, default in file["variables"]
        if name not in named
    }
    return sorted(found)


def settings_body(model: dict) -> Raw:
    """The environment variables. Args: model. Returns: HTML."""
    rows = [
        [code(s["name"]), s["type"], code(s["default"]), s["meaning"]]
        for s in model["settings"]
    ]
    service = table(["Variable", "Type", "Default in the code", "Meaning"], rows)
    # The second table holds what only compose substitutes.
    extra = table(
        ["Variable", "Default"],
        [[code(n), code(d)] for n, d in compose_only_variables(model)],
    )
    return join([service, tag("h2", "Read by the compose files only"), extra])


def service_section(service: dict) -> list:
    """Section of one compose service. Args: service. Returns: parts."""
    rows = [[code(key), value] for key, value in service["keys"]]
    return [
        tag("h3", "Service ", code(service["name"])),
        tag("p", service["purpose"]),
        table(["Key", "Value"], rows),
    ]


def compose_body(model: dict) -> Raw:
    """The compose files and their services. Args: model. Returns: HTML."""
    parts = []
    for file in model["compose"]:
        parts += [
            tag("h2", file["path"]),
            tag("p", file["purpose"]),
            tag("p", "Source: ", source_link(model, file["path"])),
        ]
        # Services in the order of the file.
        for service in file["services"]:
            parts += service_section(service)
    return join(parts)


def job_row(job: dict) -> list:
    """Table row of one CI job. Args: job summary. Returns: cells."""
    return [
        code(job["id"]),
        job["runs_on"] or "reusable workflow",
        ", ".join(job["needs"]),
        job["permissions"] or "inherited",
        join(tag("div", code(action)) for action in job["actions"]),
    ]


def workflow_body(model: dict) -> Raw:
    """The GitHub Actions workflows. Args: model. Returns: HTML."""
    headers = ["Job", "Runner", "Needs", "Permissions", "Actions"]
    parts = []
    for workflow in model["workflows"]:
        # Triggers and permissions first, then the jobs.
        parts += [
            tag("h2", workflow["name"]),
            tag("p", "Source: ", source_link(model, workflow["path"])),
            tag("p", "Runs on: ", "; ".join(workflow["triggers"])),
            tag("p", "Permissions: ", workflow["permissions"] or "none declared"),
            table(headers, [job_row(job) for job in workflow["jobs"]]),
        ]
    return join(parts)


# File name -> (title, body builder).
MAIN_PAGES = {
    "index.html": ("Overview", index_body),
    "python.html": ("Python modules", python_body),
    "javascript.html": ("JavaScript modules", javascript_body),
    "api.html": ("HTTP routes", api_body),
    "settings.html": ("Settings", settings_body),
    "compose.html": ("Compose", compose_body),
    "ci.html": ("CI workflows", workflow_body),
}


def site_pages(model: dict) -> dict[str, str]:
    """Every page of the site. Args: model. Returns: file name -> HTML."""
    commit = model["commit"]
    pages = {
        name: render_page(title, build(model), name, commit, 0)
        for name, (title, build) in MAIN_PAGES.items()
    }
    # Python modules get a page each, one folder deeper.
    for module in model["python"]:
        body = python_module_body(model, module)
        pages["python/" + slug(module["path"])] = render_page(
            module["path"], body, "python.html", commit, 1
        )
    return pages
