<!-- See docs/authoring.md (routes, fixes, boxes) or CONTRIBUTING.md (client/, tools/, docs). -->
## Summary

<!-- For code, tools, client, or docs PRs: describe the change and the local checks you ran, then remove the route-only sections below. -->

## What this adds (route / fix PRs)

Route: `routes/<family>/<from>-to-<to>.toml` on box `<family>/<box>`
New fixes: <!-- one line each: name, hop, what it fixes -->
Claims issue: #

## Model (route / fix PRs)

<!-- e.g. anthropic:claude-opus-5-5 (effort medium), 6 calls. Or "none: hand-written". -->

## Evidence

<!-- Route/fix PRs: paste .wend/pr-evidence.md here. Code/docs PRs: list the checks you ran locally. -->

## Self-review (docs/authoring.md)

- [ ] Commits are signed off (`git commit -s`, DCO)
- [ ] Local checks passed (`python3 wend check`, plus Rust checks and `client/parity.py` if touching `client/`)
- [ ] (Route/fix PRs) Every precondition is as narrow as I can make it, and `./wend verify` found no decoy hits
- [ ] (Route/fix PRs) Every fix fixes the real problem, not the symptom a check inspects; one problem per fix, load-bearing steps kept
- [ ] (Route/fix PRs) No edits to `tools/`, `adapters/`, `SPEC.md`, `.github/`, other boxes' roles, or other people's fixes (except `fires_on`)
