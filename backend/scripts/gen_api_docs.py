"""Generates docs/API.md from the live OpenAPI schema (so docs cannot drift from the code). Run: python -m scripts.gen_api_docs"""
from pathlib import Path
from app.main import app
from app.security import ROLES

def main():
    spec = app.openapi(); L = ["# AETHER REST API", "", "Generated from the FastAPI OpenAPI schema (`python -m scripts.gen_api_docs`). Interactive docs: `http://localhost:8000/docs`.", "",
        "All endpoints except `/api/health` and `POST /api/auth/login` require `Authorization: Bearer <JWT>`.", "", "## Roles → permissions", "| role | permissions |", "|---|---|"]
    L += [f"| {r} | {', '.join(sorted(p))} |" for r, p in ROLES.items()]
    L += ["", "## Endpoints", "| method | path | summary | params |", "|---|---|---|---|"]
    for path, ops in sorted(spec["paths"].items()):
        for m, o in ops.items():
            ps = ", ".join(p["name"] for p in o.get("parameters", [])); body = " + JSON body" if "requestBody" in o else ""
            L.append(f"| {m.upper()} | `{path}` | {o.get('summary','')} | {ps}{body} |")
    Path("../docs/API.md").write_text("\n".join(L) + "\n"); print(len(spec["paths"]), "paths")

if __name__ == "__main__": main()
