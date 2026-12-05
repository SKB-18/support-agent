# Deploy runbook (≈20 min, all free tiers)

Do these once; after that every merge to `main` redeploys the API by itself (`deploy-api.yml`) and `keepwarm.yml` keeps it awake.

## Fast path (after you have the accounts)
Copy `.deploy.env.example` to `.deploy.env`, fill in the five values, then:
```bash
python scripts/deploy_setup.py --check   # validates Groq, Neon (+pgvector) and the HF token
python scripts/deploy_setup.py           # creates the Space, sets GitHub secrets/vars, triggers the deploy
```
Steps 1-3 below are what that script automates; step 4 (Vercel) stays manual.

## 0. Check the limits (they change)
Groq: console.groq.com → Limits (note RPM/TPD for `llama-3.3-70b-versatile`, `llama-3.1-8b-instant`, `whisper-large-v3-turbo`).
Gemini: ai.google.dev pricing page (free-tier model id). If an id differs, set `GROQ_MODEL_PRIMARY`, `GROQ_MODEL_SMALL`, `GEMINI_MODEL`, `STT_MODEL`.

## 1. Keys
- Groq key: console.groq.com/keys
- Gemini key: aistudio.google.com/apikey
- `SESSION_SECRET`: `python -c "import secrets;print(secrets.token_hex(32))"`

## 2. Database (Neon)
neon.tech → new project → copy the **pooled** connection string (add `?sslmode=require`). In the SQL editor run `CREATE EXTENSION IF NOT EXISTS vector;`. The API creates tables on boot and the container ingests the policies on start.

## 3. API (Hugging Face Space)
1. huggingface.co/new-space → SDK **Docker**, blank, public.
2. Space → Settings → Variables and secrets. Secrets: `DATABASE_URL`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `SESSION_SECRET`. Variables: `ALLOWED_ORIGINS=https://<your-vercel-domain>`, `TRUST_PROXY=1`, `CHAOS_ENABLED=true`.
3. GitHub repo → Settings → Secrets and variables → Actions: secret `HF_TOKEN` (HF write token), variables `HF_SPACE=<user>/<space>`, `API_URL=https://<user>-<space>.hf.space`.
4. Actions → deploy-api → Run workflow (first deploy; later ones are automatic). Build takes ~5 min.

## 4. Web (Vercel)
vercel.com → Add New → Project → import the repo → **Root Directory `apps/web`** → env `NEXT_PUBLIC_API_URL=<API_URL>` → Deploy. Then put the Vercel domain into the Space's `ALLOWED_ORIGINS` and restart the Space.

## 5. Verify
```bash
python scripts/smoke.py <API_URL> --chat      # 8 checks incl. one real streamed answer
python evals/run_eval.py                      # re-calibrate τ with real embeddings if you changed the model
```
Open the site, run the 6 scenario buttons, open the drawer, try Voice (Chrome/Edge). Test once from your phone.

## Troubleshooting
| Symptom | Fix |
|---|---|
| UI says “waking up” for >1 min | Space was asleep; wait, or hit Actions → keepwarm → Run |
| CORS error in console | `ALLOWED_ORIGINS` must equal the exact Vercel origin (no trailing slash) |
| `readyz` 503 | wrong `DATABASE_URL`, or the `vector` extension is missing |
| 429 from the API | per-IP or daily budget limit (by design); raise `RATE_CHAT_PER_MIN` / `DAILY_TURN_BUDGET` |
| Voice: no sound | browser TTS needs a user gesture (click Voice first) and a system voice; use Chrome/Edge |
