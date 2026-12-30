# Pull-request check: `runlab verdict`

`runlab verdict` turns a comparison into a GitHub pull-request check (difference, 95% CI, and
pass/fail status). Choose the path that matches where your seeds run:

| Where seeds train | Setup |
|---|---|
| **Inside GitHub Actions** | Commit `.runlab/verdict.yml` + add [`runlab-action@v1`](https://github.com/omer-nachman/runlab-action) (keyless on personal repos) |
| **Outside CI** (GPU box / cluster) | Commit `.runlab/verdict.yml` + install the RunLab GitHub App (`runlab link` for org repos) — no workflow YAML |

### 1. Commit `.runlab/verdict.yml` to your default branch

```yaml
paths: ["train/**", "configs/**"]   # other changes get a neutral check
project: my-model
checks:
  - a: "pr-{pr}-{sha7}"             # this PR's seeds
    b: "base-{pr}-{sha7}"           # base branch's seeds, from the same job
    metric: val_acc
    expect: better
```

The spec is always read from the PR's **base** commit so a PR cannot loosen its own bar; `{sha7}`
gives each push fresh arm names to avoid `peeking`; and `refused`, `insufficient` (< 2 seeds), and
unknown spec keys always fail.

### 2a. GitHub Actions (`runlab-action`)

Train both arms in CI (printing `RESULT:` lines with `seed=`), then add
[runlab-action](https://github.com/omer-nachman/runlab-action):

```yaml
permissions:            # list all four: GitHub turns off any you leave out
  contents: read        # check out the code
  checks: write         # post the check
  pull-requests: write  # post the comment
  id-token: write       # prove to RunLab which repository this job runs in

# ... after training both arms:
- uses: omer-nachman/runlab-action@v1
  with:
    results: |
      out/pr/*.txt --arm pr-{pr}-{sha7}
      out/base/*.txt --arm base-{pr}-{sha7}
```

**No key needed on personal repositories:** run `runlab login` once and leave `runlab-key` /
`RUNLAB_TOKEN` unset; RunLab accepts the job via GitHub OIDC for recording, planning, and comparing
results only. For an organization repository, use the GitHub App below (also no key) or pass a
key from `runlab login` as a secret (`runlab-key:` / `RUNLAB_TOKEN`). Pull requests from forks get
no verdict.

<details>
<summary>Run <code>runlab verdict</code> directly without <code>runlab-action</code></summary>

```bash
pip install -U "runlab-client[yaml]"
runlab verdict --post \
  --results "out/pr/*.txt --arm pr-{pr}-{sha7}" \
  --results "out/base/*.txt --arm base-{pr}-{sha7}"
```

</details>

### 2b. Without a workflow: the RunLab GitHub App

When the RunLab GitHub App is installed on the repository, it posts the same `runlab verdict` check
on every PR using the base branch's `.runlab/verdict.yml` and the results you record from anywhere
(`result()`, `record()`, `runlab import`, or `runlab worker`). Personal repositories link
automatically when you sign in; for an organization repository, link it once:

```bash
pip install -U runlab-client
runlab login                       # sign in with GitHub
runlab link acme/resnet            # every project of yours; or --project "resnet-*"
```

<details>
<summary>GitHub App link rules (org permissions, scoping, <code>--replace</code>, <code>unlink</code>)</summary>

- An organization repository can be linked by anyone with full control of it on GitHub (its top
  role, the one that changes settings). RunLab verifies installation and role through GitHub as the
  App — nothing to store or rotate.
- Checks read only your linked projects; a spec row outside the link fails as not granted without
  reading it.
- One link per repository: re-linking updates its projects; pass `--replace` to take over another
  user's link (after the same permission check).
- `runlab link` (no arguments) lists your links; `runlab unlink acme/resnet` removes one. Unlinked
  repositories receive a neutral "Not set up" check that never blocks merges.

</details>

<details>
<summary>Spec keys, flags, and exit codes</summary>

`runlab verdict` writes a table to the job summary; `--post` also updates a `runlab verdict` check
run and one PR comment. Use `--spec-from head` to test a spec before merging. Placeholders `{pr}`,
`{sha}`, `{sha7}`, and `{branch}` expand in spec fields (`project`, `a`, `b`, `metric`) and in
`--results` `--project P` / `--arm A` values (not in file globs). JSON specs work without the
`[yaml]` extra.

| Spec key | Default | Meaning |
|---|---|---|
| `paths` | all paths | Globs (`*`, `**`, `dir/`). PRs touching none get a neutral check and record nothing. |
| `project` | none | Default project for rows that omit `project`. |
| `a`, `b` | required | Treatment and baseline arm names. |
| `metric` | required | Metric to compare. |
| `expect` | `better` | `better` (`a_better`), `not_worse` (`a_better`/`equivalent`/`non_inferior`, needs `margin`), or `different` (`a_better`/`b_better`). |
| `margin` | none | Smallest difference that matters, in metric units. |
| `better` | `auto` | `higher`, `lower`, or `auto`. |
| `alpha` | `0.05` | Significance level (CI is `1 − alpha`). |
| `missing` | `failure` | Result when an arm has no results yet: `failure` or `neutral`. |

Exit codes: `0` every row met `expect` (or no verdict needed), `4` a row failed, `2` spec, results
file, RunLab, or GitHub error.

</details>

[Back to the client guide](https://github.com/omer-nachman/runlab-python/blob/main/README.md)
