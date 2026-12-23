# CL-0300 trash spec: review log

Reviews of [the spec](../specs/CL-0300-trash.md).

## Cold-eyes loop log

| Loop | Date | Lanes | Q1 | Q2 | Q3 | Q4 | Outcome |
|------|------|-------|----|----|----|----|---------|
| 1 | 2026-12-23 | 2 | 1 | 1 | 1 | 0 | 3 verified, 3 fixed, 0 dismissed. Both lanes held all four questions. Q3 (both lanes): nothing cleared a trashed row's sent note after Google refused the create. Q1 (one lane; the other left it open): a contact restored during a running sync was not deferred by it; reproduced against `google_sync.py`, then again with the fix, which 202 existing sync tests accept. Q2 (one lane): moving merged contacts before `_write_contact` would refuse long values they hold. Google's real behaviour could not be run here. |
| 2 | 2026-12-23 | 2 | 1 | 0 | 0 | 0 | 1 verified, 1 fixed, 0 dismissed. Both lanes held all four questions and both found it: `_relink_renamed` would delete for good a contact restored during a running sync, when Google renames another to its name. Confirmed by reading the function, not run. **Capped at 2, not converged; a calm cap:** the finding is on text of the first draft, not on a fix (0 of 1). No reviewer has read this fix. The whole document was the change under review, so there is no second share. |
