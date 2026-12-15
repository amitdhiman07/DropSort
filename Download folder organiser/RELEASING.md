# Releasing a DropSort update

Users get updates **only when you publish a release**. Pushing to `main` on its own changes nothing for them.

## The easy way: DropSort Publisher

The Publisher lives in its own **private** repo (`amitdhiman07/dropsort-publisher`), so people who clone DropSort don't get it. Keep it next to this repo and run:

```bash
cd ~/Desktop/Interseting/dropsort-publisher
python3 publish.py
```

It finds the `DropSort` folder beside it. If DropSort is elsewhere, use `python3 publish.py --repo PATH` once.

A page opens in your browser, running on this computer only. On it you can:

- **Save your changes to GitHub:** the same as commit and push. This doesn't send anything to users.
- **Publish an update:** pick the version, write the message users see, and click Publish.
- **Stop a release:** users who haven't installed it won't be offered it. This needs `gh auth login` once.
- **Roll back:** send everyone back to an older version's code, shipped as a new version.

The Publisher uses your own Git and GitHub sign-in. It isn't in the public repo, so users never get it, and nobody without write access to the repo can publish with it.

## Ship an update from Terminal (one command)

From the `Download folder organiser` folder, on `main`, with everything committed:

```bash
python3 scripts/release.py 0.2.0 "Smarter PDF sorting and faster startup"
```

- The version must be newer than the current one, in the form `1.2.3`.
- The message is what users see in the update pop-up, so write it for them.
- To check everything without changing anything, add `--dry-run`.

The script runs the tests and sets the version in `dropsort/__init__.py` and `pyproject.toml`. It then commits, creates the tag `v0.2.0`, and pushes `main` and the tag.

## What happens next

1. **GitHub:** pushing the tag starts `.github/workflows/release.yml` at the repo root. It runs the tests again and checks that the tag matches the app version. It then builds `dropsort-update.zip` and its `.sha256` checksum, and publishes the Release. You can watch it under **Actions** on GitHub; it takes about 2–3 minutes.
2. **Each user's DropSort:** it checks for a new release when it starts and every 6 hours after that. When it finds one, it shows **"DropSort update ready"** with **Update now** and **Later**.
3. **Update now:** DropSort downloads the package and checks its SHA-256. It installs only if the check passes. It then updates dependencies if `requirements.txt` changed, removes files you deleted, and restarts. User settings, history and `.venv` are kept.

## Manual way (no script)

```bash
# set the same version in dropsort/__init__.py and pyproject.toml, commit, then:
git tag -a v0.2.0 -m "Smarter PDF sorting and faster startup"
git push origin main v0.2.0
```

## Good to know

- **Bad release?** Publish a fixed, newer version (for example `0.2.1`). Users only move forward; there's no rollback to an older version.
- **Draft and pre-releases** are never offered to users.
- **A release made by hand** in the GitHub website, without `dropsort-update.zip` and its `.sha256` file, is not offered either. Always release through the tag, so the workflow builds the package.
- **Git clones** (for example a developer machine) are never overwritten. They are told to run `git pull` instead.
- **The checksum** protects against broken or altered downloads. It does not protect against someone who controls your GitHub account. To protect against that, the next step is signing releases.
