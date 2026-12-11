# Deploying MindMirror to Render

End-to-end: push to GitHub, connect to Render, share the permanent URL.
Takes about 5–7 minutes of clicking.

## 0. Prerequisites

- A GitHub account
- A Render account (free — [render.com/register](https://render.com/register))
- Your Anthropic API key (`ANTHROPIC_API_KEY`) — the one in your local `.env`.
  Without it the app still deploys and the LLM agent runs in simulation mode.

The repo already has the two files Render needs: `Dockerfile` and
`render.yaml`. You won't touch them.

## 1. Push the project to GitHub

From the **repo root** (`BMSCE_Hackathon/`, not `mindmirror/`):

```bash
cd C:\Users\dheer\OneDrive\Desktop\BMSCE_Hackathon

git init
git add .
git commit -m "MindMirror · initial import"

# Create an empty repo at github.com/<you>/mindmirror (public or private), then:
git branch -M main
git remote add origin https://github.com/<you>/mindmirror.git
git push -u origin main
```

> **Important:** your `.env` file is already listed in `.gitignore` — your
> API key is not pushed. If you're paranoid, double-check with `git status`
> before the first commit that `.env` is not staged.

## 2. Deploy on Render

1. Go to [render.com/dashboard](https://dashboard.render.com) → **New +** →
   **Blueprint**.
2. Click **Connect GitHub** and authorize Render to see the new repo.
3. Pick your `mindmirror` repo.
4. Render reads `render.yaml`, finds the `mindmirror` service, and shows a
   summary. Click **Apply**.
5. On the first build Render will prompt for any secret-marked env vars.
   Paste your `ANTHROPIC_API_KEY` value when it asks. That's the only secret.
6. Click **Create resources**. Render starts the build — it will build the
   Docker image, install Python and Node deps, build the React bundle, and
   launch uvicorn.

First build takes **3–5 minutes**. You can watch the logs stream live in
the Render dashboard.

## 3. Done — share the URL

Once the service is live (green dot, "Deploy live"), your teammates can
open:

```
https://mindmirror-<random-suffix>.onrender.com
```

- `/` — marketing landing
- `/app` — live analyzer (opens on the Playground, which needs no sign-in)
- `/api/health` — quick health probe. `"llm_enabled": true` means the key
  was picked up; `"github_enabled": true` means GitHub sign-in is on.

## Settings on Render

`render.yaml` sets the model, effort and timeout. Two values are yours to
add under **Dashboard → your service → Environment**:

| Variable | What it does | If it is missing |
|---|---|---|
| `ANTHROPIC_API_KEY` | The LLM agent is Claude | The built-in simulator answers, and says so |
| `GITHUB_CLIENT_ID` | "Sign in with GitHub" and the repository tabs (see the README for the one-time OAuth app setup; the same Client ID works locally and on Render) | Playground and demo scenarios only |

Saving a variable redeploys the service.

## Notes

- **Render free tier** spins down after 15 minutes of idle traffic. The
  first request after that takes ~30 seconds to cold-boot. Upgrading to the
  $7/mo Starter tier keeps it warm.
- Every new commit on `main` re-deploys automatically (that's what
  `autoDeploy: true` in `render.yaml` does).
- **State does not survive a redeploy or a restart.** The decision log,
  risk debt, author history and the RL agent's deployed policy and verdicts
  are files on the container's disk; each fresh container starts from the
  seeded first-run state, with the RL agent on the hand-written rules.
- **The RL lab trains on the server.** A run that takes a second on a laptop
  takes several on the free tier's shared CPU. The server trains one run at
  a time and answers "try again in a moment" if a second request would wait
  too long.
- The server only serves files from the built frontend. A request for
  anything else (`/..%2f.env`, source files) gets the app page.
- To rotate the API key: **Dashboard → your service → Environment → edit
  `ANTHROPIC_API_KEY`**. Render will redeploy.
- To run it locally the same way it runs on Render:
  ```bash
  docker build -t mindmirror .
  docker run -e ANTHROPIC_API_KEY -p 8000:8000 mindmirror   # passes the key from your shell
  # → http://localhost:8000
  ```
