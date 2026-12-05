"""One-shot, idempotent deploy setup. Needs a git-ignored `.deploy.env` (copy .deploy.env.example). Never prints secrets.

  python scripts/deploy_setup.py --check     # validate every credential only
  python scripts/deploy_setup.py             # create/update the HF Space, GitHub secrets, run the deploy
Run it again after you know the Vercel URL (set VERCEL_URL) to update CORS on the Space.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = ["GROQ_API_KEY", "DATABASE_URL", "HF_TOKEN", "SESSION_SECRET"]


def load(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def space_url(user: str, space: str) -> str:
    slug = re.sub(r"[^a-z0-9-]", "-", f"{user}-{space}".lower())
    return f"https://{slug}.hf.space"


def missing(cfg: dict[str, str]) -> list[str]:
    return [k for k in REQUIRED if not cfg.get(k)]


def check(cfg: dict[str, str]) -> str:
    """Validate credentials; returns the HF username. Raises SystemExit with a clear message on the first failure."""
    import httpx
    import psycopg
    from huggingface_hub import HfApi

    r = httpx.get("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {cfg['GROQ_API_KEY']}"}, timeout=20)
    print("groq key:", "ok" if r.status_code == 200 else f"FAILED ({r.status_code})")
    if r.status_code != 200:
        sys.exit(1)
    try:
        with psycopg.connect(cfg["DATABASE_URL"], connect_timeout=20, autocommit=True) as c:
            c.execute("CREATE EXTENSION IF NOT EXISTS vector")
            c.execute("SELECT '[1,2]'::vector")
        print("neon db + pgvector: ok")
    except Exception as e:  # noqa: BLE001
        sys.exit(f"neon db: FAILED ({type(e).__name__}) - check the pooled connection string and ?sslmode=require")
    try:
        user = HfApi(token=cfg["HF_TOKEN"]).whoami()["name"]
        print("huggingface token: ok")
    except Exception as e:  # noqa: BLE001
        sys.exit(f"huggingface token: FAILED ({type(e).__name__}) - it needs WRITE access")
    return user


def gh(*args: str, stdin: str | None = None) -> None:
    subprocess.run(["gh", *args], input=stdin, text=True, check=True, cwd=ROOT)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--env", default=str(ROOT / ".deploy.env"))
    a = ap.parse_args()
    p = Path(a.env)
    if not p.exists():
        sys.exit(f"{p.name} not found: copy .deploy.env.example and fill it in")
    cfg = load(p)
    if m := missing(cfg):
        sys.exit("missing in .deploy.env: " + ", ".join(m))
    user = check(cfg)
    if a.check:
        return
    from huggingface_hub import HfApi

    space = cfg.get("HF_SPACE_NAME", "support-agent-api")
    repo = f"{user}/{space}"
    api = HfApi(token=cfg["HF_TOKEN"])
    api.create_repo(repo, repo_type="space", space_sdk="docker", exist_ok=True)
    for k in ("DATABASE_URL", "GROQ_API_KEY", "GEMINI_API_KEY", "SESSION_SECRET"):
        if cfg.get(k):
            api.add_space_secret(repo, k, cfg[k])
    origins = "http://localhost:3000" + (f",{cfg['VERCEL_URL'].rstrip('/')}" if cfg.get("VERCEL_URL") else "")
    for k, v in {"ALLOWED_ORIGINS": origins, "TRUST_PROXY": "1", "CHAOS_ENABLED": "true"}.items():
        api.add_space_variable(repo, k, v)
    url = space_url(user, space)
    gh("secret", "set", "HF_TOKEN", stdin=cfg["HF_TOKEN"])
    gh("variable", "set", "HF_SPACE", "--body", repo)
    gh("variable", "set", "API_URL", "--body", url)
    gh("workflow", "run", "deploy-api.yml")
    print(f"\nSpace: https://huggingface.co/spaces/{repo}\nAPI_URL: {url}\nDeploy triggered (≈5 min). Watch: gh run watch")
    print("Next: import the repo in Vercel (root apps/web, env NEXT_PUBLIC_API_URL=" + url + "), then set VERCEL_URL here and re-run.")


if __name__ == "__main__":
    main()
