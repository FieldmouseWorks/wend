# Authoring an upgrade path in wend

Step-by-step guide for contributing a box, fixes, and a route. If anything here contradicts what `wend` prints, the tool is right.

## 0. Requirements

- A throwaway Linux machine or VM where you have root (the sandbox uses chroot and mount).
- Python 3.11+ and `rsync`, plus `debootstrap` for Debian/Ubuntu boxes, or `rpm2cpio`, `cpio`, `curl`, and `iproute2` for EL boxes (~25 GB free disk for EL).

```sh
python3 wend check            # must print "...: ok" and refuse every broken test case
```

## 1. Pick and claim work

```sh
python3 wend list             # routes, boxes, and wanted.toml
```

`wanted.toml` lists requested paths (`wanted` issues) and user failures (`route-gap` issues). Comment `claim` on an issue to claim it (expires after 14 days without a PR). To file a gap from a failed run, run `python3 wend report <run file>`.

## 2. Ensure a matching box exists

A **box** (`boxes/<family>/<name>/box.toml`) defines a starting release, packages, local config, and health checks. Reuse an existing box if one matches, or copy the closest one and include `services` and `current` in `[roles]`. Submit a new box in its own PR (`add box: <family>/<name>`) before adding fixes.

## 3. Configure a model

```sh
export WEND_MODEL=<provider>:<model>   WEND_API_KEY=...
export WEND_MODEL=openai:<model>       WEND_BASE_URL=http://localhost:11434/v1
export WEND_MODEL=agent                WEND_AGENT_NAME="<agent>"   # you answer interactively
```

With `WEND_MODEL=agent`, run `discover` in the background; when a hop fails it prints `WEND AGENT QUESTION: read .wend/agent/ask-N.md and write your JSON answer to .wend/agent/answer-N.json` and waits.

## 4. Discover fixes

```sh
sudo -E python3 wend discover debian etch trixie debian/etch-web
```

Kept fixes go to `fixes/`, get pinned in the route, and save the run under `.wend/runs/`. On `FAIL`, inspect `final.failed_logs` in the last run, retry, or open an issue describing the wall you hit.

## 5. Self-review and verify

Check each new file in `fixes/`: narrowest valid precondition, fixes the root problem, one problem per fix (keeping load-bearing `repair` steps), clear `meta.name` matching filename, and `meta.note` if site-local. After editing a fix, run `python3 wend check --repin`.

Then run the full local verification before opening a PR:

```sh
sudo -E python3 wend verify --base origin/main
```

It replays touched routes across every matching box in the family (including decoys) and writes `.wend/pr-evidence.md`. Wait for `VERIFIED`.

## 6. Open the PR

- Branch: `route/<family>-<from>-to-<to>-<box>` or `box/<family>-<name>`
- Title: `route: <family> <from> -> <to> on <box> (N new fixes)`
- Body: paste `.wend/pr-evidence.md` into the PR template.
- Sign off commits (`git commit -s`, DCO).
- Commit only `fixes/` and `routes/` (never `.wend/` or unattested `runs/`). After CI replays pass, file CI's attested runs as described in [CONTRIBUTING.md](../CONTRIBUTING.md#how-runs-land).
