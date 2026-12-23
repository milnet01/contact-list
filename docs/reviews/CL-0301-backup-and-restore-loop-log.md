# CL-0301 — review-contract loop log

Rows for [the CL-0301 spec](../specs/CL-0301-backup-and-restore.md).

## Cold-eyes loop log

| Loop | Date | Lanes | Q1 | Q2 | Q3 | Q4 | Outcome |
|------|------|-------|----|----|----|----|---------|
| 1 | 2026-12-23 | 2 | 3 | 2 | 0 | 0 | 5 verified, 5 fixed, 0 dismissed. Genre spec; both lanes held every question and read the whole document; each arrived with a git snapshot. Fixed: the safety copy could not take locks already held; a restore finished after a crash did not know which file to spare when pruning; the lock did not reach a second copy of the app (both lanes, one as an open question; now an SQLite lock, measured); contacts present in both databases got needless `creates_sent` rows; restored photos were not flushed to disk before `ready` went (a lane's open question). One open question resolved clean: `contact_photo_sources` stays as backed up, now said. No span: the whole document is new. |
