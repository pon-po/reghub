# Vendored autoreg scripts

Unmodified copies of auto-registration scripts from the
[reform](https://git.reformboss.com/reform) Gitea instance (published from the
[@AlStack](https://t.me/AlStack) channel).  `reghub/providers/reform_*.py`
wraps these scripts; the scripts themselves are never rewritten in-tree —
update them by re-cloning and re-copying, then re-run the adapter.

| directory | source repo | commit (2026-12-04) | adapter |
|---|---|---|---|
| `jev-decision-hub/` | https://git.reformboss.com/reform/jev-decision-hub | `a141bf2` | `reghub/providers/reform_jev.py` |
| `klio-autoreg/` | https://git.reformboss.com/reform/klio-autoreg | `f78a310` + operator's finished working tree (2026-12-05, see below) | `reghub/providers/reform_klio.py` |
| `unrestricted-autoreg/` | https://git.reformboss.com/reform/unrestricted-autoreg | `1ab29d0` | `reghub/providers/reform_ur.py` |

`klio-autoreg/` was replaced on 2026-12-05 with the operator's finished copy
(`test_proj/wtf/klio-autoreg`: upstream `f78a310` plus uncommitted work --
`run.py`, `klio_actions.py` action-id discovery, `klio_batch.py`,
`klio_autopilot.py`, `proxy_finder.py`, neighbours.sh mail, signup/auth
lanes).  Only code and docs were copied; its `bank.jsonl`, `sessions.jsonl`,
`pending.jsonl`, `keys_*.txt`, `egress.txt` and logs stay out of the tree.

`jev-decision-hub` ships an MIT LICENSE; the other two carry the upstream
channel notice only.  Never commit real credentials here (`keys.txt`,
`sessions.jsonl`, filled `config.json`): adapters run the scripts from a
scratch directory, so the vendored copies stay output-free.
