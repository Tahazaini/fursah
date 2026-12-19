**English** | [العربية](DEPLOY.ar.md)

# Day 5: run FURSAH in a container, then deploy it on Render

You will do four things, in this order:

1. Build the backend into a Docker image and run it on your laptop.
2. Put the code in your own GitHub repository.
3. Deploy it on Render: the backend as a Docker web service, the frontend as a static site.
4. Change the deployed backend, see it break, and roll it back.

**Done when:** your frontend's `onrender.com` link opens on your phone and returns real search results.

```text
your phone or laptop
   │  1. loads the page (HTML, JS)
   ▼
Static Site  ── fursah-web.onrender.com
   │  2. the page calls the API from the browser
   ▼
Web Service (Docker)  ── fursah-api.onrender.com
   │  3. the backend calls the model with your key
   ▼
OpenRouter
```

The model key lives only on the backend. The frontend is public files; anything in it, anyone can read.

## What you need

- Docker Desktop, running. Check with `docker version`.
- A GitHub account and Git on your laptop.
- A Render account. Sign up at [dashboard.render.com](https://dashboard.render.com) with **GitHub**, and stay on the free **Hobby** workspace. If Render asks for a payment card, stop and tell the instructor.
- Your OpenRouter key.

## Step 1: run the backend in a container

Run these from `fursah-starter/`, the folder that holds `Dockerfile`.

**Build the image.** Docker reads `Dockerfile`, installs `backend/requirements.txt`, and copies `backend/app/` and `data/` into the image:

```bash
docker build -t fursah-api .
```

**Run a container from it.** `-p 8000:8000` connects port 8000 on your laptop to port 8000 inside the container. `--env-file` passes your settings, including the key, into the container:

```bash
docker run --rm -p 8000:8000 --env-file backend/.env fursah-api
```

No `backend/.env` yet? Pass only the key: `docker run --rm -p 8000:8000 -e OPENROUTER_API_KEY=<your key> fursah-api`.

Two things in `backend/.env` break the container. Docker keeps quotes as part of the value, so write `OPENROUTER_API_KEY=sk-...`, not `OPENROUTER_API_KEY="sk-..."`. And if you turned Phoenix on for Day 4, set `FURSAH_PHOENIX_ENABLED=false`: the image doesn't include the tracing packages.

**Check it** in your browser:

1. Open `http://localhost:8000/health`. You see `{"status":"ok","service":"fursah-api"}`.
2. Open `http://localhost:8000/docs`, the API's own test page. Open **POST /api/v1/discover**, choose **Try it out**, replace the body with the one below, and choose **Execute**:

```json
{"query": "أبي دورة في تحليل البيانات", "profile": {"interests": [], "skills": null}, "constraints": {}}
```

The response shows `"status": "ok"` and up to three recommendations. Stop the container with `Ctrl+C` in its terminal.

### What the image already contains

`backend/.env` never enters the image: `.dockerignore` leaves it out, so your key is not baked into a file someone could download. The Dockerfile sets the three classroom settings itself, so the container behaves the same on your laptop and on Render:

| Setting in the Dockerfile | Value | Why |
|---|---|---|
| `FURSAH_EVALUATION_TIME` | `2026-10-18T12:00:00+03:00` | The data is fictional and dated for this day. With today's date, most deadlines have passed and searches return `no_match`. |
| `FURSAH_MODEL_NAME` | `thinkingmachines/inkling-2-small` | The model the course was evaluated with. |
| `FURSAH_REASONING_EFFORT` | `low` | Same as `backend/.env.example`. |

A value you set on Render, or pass with `--env-file` or `-e`, replaces these. The key is the one setting you always pass yourself.

## Step 2: put the code in your own GitHub repository

Render deploys from a Git repository, and redeploys each time you push to it.

1. On GitHub, create a new **private** repository, for example `fursah`. Don't add a README, `.gitignore` or license.
2. In a terminal, go to the top folder of the code you received. If you cloned it, that's the clone's folder. If you unzipped it, that's the unzipped folder.
3. Run the commands below, replacing `<you>` with your GitHub username. Two messages are fine and you can go on: `git remote remove origin` says there is no such remote, or `git commit` says there is nothing to commit.

```bash
git init
git remote remove origin
git remote add origin https://github.com/<you>/fursah.git
git add -A
git commit -m "FURSAH for Day 5"
git push -u origin HEAD:main
```

**Check:** on GitHub, your repository shows the code. `backend/.env` must **not** appear. `.gitignore` excludes it. If you see it, your key is exposed: delete the key in OpenRouter and make a new one, then delete the repository and ask the instructor.

**Give Render access to it.** In Render, choose **New → Web Service**. Under **Git Provider**, connect GitHub if you haven't. If your new repository isn't in the list, choose **Configure GitHub** (or **Configure account**) and add the repository to Render's access.

## Step 3: deploy the backend

In Render, choose **New → Web Service** and pick your repository.

| Setting | Value |
|---|---|
| Name | `fursah-api` or any name. Render builds the link from it, and may add a few characters if the name is taken. |
| Branch | `main` |
| Language | `Docker` |
| Root Directory | `fursah-starter`, the folder that holds `Dockerfile`. If `Dockerfile` is at the top of your repository, leave it empty. |
| Dockerfile Path | `./Dockerfile` |
| Instance Type | `Free` |

Under **Environment Variables**, add one:

| Name | Value |
|---|---|
| `OPENROUTER_API_KEY` | Your key |

Under **Advanced**, set **Health Check Path** to `/health`. Then choose **Deploy Web Service**.

Render now does what you did in step 1: it clones your repository, runs `docker build`, and starts a container from the image. It sets `PORT` (10000 by default) and the Dockerfile's last line makes the app listen on it. You don't set `PORT` yourself. Watch the build in the **Logs** tab.

**Check:** the log ends with `Your service is live`. Copy the backend's link from the top of its page in Render. Open `<backend link>/health` and see `{"status":"ok","service":"fursah-api"}`. Then open `/ready`: it returns `"status":"ready"`. If it returns 503 and `details` says `no API key is set`, the key is missing.

## Step 4: deploy the frontend

Choose **New → Static Site** and pick the same repository.

| Setting | Value |
|---|---|
| Name | `fursah-web` or any name |
| Branch | `main` |
| Root Directory | The same as the backend, usually `fursah-starter`. **Not** `fursah-starter/frontend`: the frontend reads a file from `data/`. |
| Build Command | `cd frontend && npm ci && npm run build` |
| Publish Directory | `frontend/dist` |

Under **Environment Variables**, add one:

| Name | Value |
|---|---|
| `VITE_API_BASE_URL` | The backend link you copied in step 3, for example `https://fursah-api.onrender.com`. Start with `https://`, with no path and no `/` at the end. |

Choose **Deploy Static Site**.

Render runs the build once and serves the files. The backend link is written into the JavaScript **at build time**. If you change it later, use **Save, rebuild, and deploy**. If the variable is missing, the build stops with an error that names it.

**Check:** the deploy shows **Live**, and your frontend link opens the app.

## Step 5: let the frontend call the backend

The page now loads, but a search fails: the browser blocks a page on one address from reading answers from another address unless that address allows it. This is CORS.

Go back to the **backend** service, open **Environment**, and add:

| Name | Value |
|---|---|
| `FURSAH_ALLOWED_ORIGINS` | Your frontend link, exactly as the browser shows it, for example `https://fursah-web.onrender.com`. No path, no `/` at the end. |

Choose **Save and deploy**. Render starts the same image again with the new setting. Nothing is rebuilt.

**Check:** open your frontend link on your phone and search. You get results.

## Step 6: check the four kinds of answer

Run each search in your deployed frontend. The backend answers with one of four statuses:

| Status | How to get it | What you see |
|---|---|---|
| `ok` | Search `أبي دورة في تحليل البيانات`. | Up to three recommendations, each showing the IDs of its sources. |
| `no_match` | Search `أبحث عن فعالية في تصميم الملصق الثقافي`. | «لم نجد فرصًا تدعمها البيانات». The app invents nothing. |
| `needs_info` | Open **تعديل**, add **جدة** under the preferred cities, choose **حفظ الملف**, then search `أبحث عن دورة في تحليل البيانات في الرياض`. | «نحتاج إلى معلومات إضافية»: your saved city and your search disagree, so the app asks which to use. |
| `error` | Shown in step 7: remove the key. | «تعذّر إكمال البحث» with the code `FURSAH_MODEL_NOT_CONFIGURED`. |

Remove **جدة** from your profile after the `needs_info` check.

Open your browser's developer tools, **Network** tab, while you search. The request goes to your `onrender.com` backend, not to `localhost`.

## Step 7: change, break, and roll back

Each deploy on Render is a version you can go back to. On the backend service, open **Events** or **Deploys** to see the list.

1. **Note the working version.** Write down the top deploy's time and commit.
2. **Release a bad change.** In **Environment**, delete `OPENROUTER_API_KEY` and choose **Save and deploy**.
3. **See it fail.** When the new deploy is live, search again. You get `error` with `FURSAH_MODEL_NOT_CONFIGURED`. `/health` still says `ok`: the process is running, but the app can't do its job. `/ready` says 503.
4. **Roll back.** In the deploy list, find the previous working deploy and choose **Rollback**, then confirm.
5. **Check the recovery.** Search again: results are back, and `/ready` says `ready`. The rollback runs the earlier deploy with its code **and its environment variables**, so the key is back in the running service.
6. **Fix the setting for good.** The rollback did not change the service's **Environment** page: the key is still missing there, and the next deploy would break again. Add `OPENROUTER_API_KEY` back and choose **Save and deploy**. Check `/ready` again.
7. **Turn auto-deploy back on.** A rollback from the dashboard switches auto-deploy off so your next push doesn't undo it by accident. In **Settings**, set **Auto-Deploy** back to **On Commit**.

Rollback stops the damage at once; the fix in step 6 makes it last. That is the usual order in production too.

**Try it with code instead.** Change one visible word in `frontend/src/`, then run `git commit -am "Change a label"` and `git push origin HEAD:main`. The static site rebuilds on its own, and so does the backend, because both watch the same folder. Check the word on your phone, then roll back the static site the same way.

## Free plan limits

These are Render's limits at the time of writing; check [render.com/docs/free](https://render.com/docs/free).

- A free web service **sleeps after 15 minutes** without traffic. The next request wakes it, which takes about a minute. Open `/health` a few minutes before you demo. Static sites don't sleep.
- Files the app writes to disk are lost at every deploy, restart or sleep.
- Rollback only goes back a few deploys.
- Builds and bandwidth have a monthly allowance. A class's worth of deploys stays far below it.

## When something fails

Read the logs first. A build failure shows in that deploy's log. A crash at startup shows in **Logs**.

| What you see | Cause | Fix |
|---|---|---|
| Build fails with a `COPY` error | Root Directory is wrong | Set it to the folder that holds `Dockerfile`, usually `fursah-starter` |
| The repository isn't in Render's list | Render's GitHub app can't see it | **Configure GitHub** and add the repository |
| Static site build stops asking for `VITE_API_BASE_URL` | The variable isn't set | Set it, then **Save, rebuild, and deploy** |
| The page opens but every search says it can't reach the service | `FURSAH_ALLOWED_ORIGINS` doesn't match the frontend link exactly (a `/` at the end breaks it), `VITE_API_BASE_URL` is wrong, or the backend is asleep | Check each in that order; open `<backend>/health` to wake it |
| Search returns `FURSAH_MODEL_NOT_CONFIGURED` | No key on the backend | Add `OPENROUTER_API_KEY`, **Save and deploy** |
| Search returns `FURSAH_MODEL_KEY_REJECTED` | OpenRouter refused the key | Copy the key again into the backend's `OPENROUTER_API_KEY` |
| Search returns `FURSAH_MODEL_NO_CREDITS` | The OpenRouter account has no credit left | Ask the instructor |
| Most searches return `no_match` | `FURSAH_EVALUATION_TIME` was added on Render, possibly empty, which means today's date | Delete it from Render's variables; the Dockerfile sets it |
| The first search takes a minute | The free service was asleep | Wait; the next ones are fast |
| `FURSAH_PHOENIX_ENABLED=true` and the service crashes | The image doesn't include the tracing packages | Leave Phoenix off on Render |
