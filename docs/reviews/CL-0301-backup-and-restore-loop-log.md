# CL-0301 — review-contract loop log

Rows for [the CL-0301 spec](../specs/CL-0301-backup-and-restore.md).

## Cold-eyes loop log

| Loop | Date | Lanes | Q1 | Q2 | Q3 | Q4 | Outcome |
|------|------|-------|----|----|----|----|---------|
| 1 | 2026-12-23 | 2 | 3 | 2 | 0 | 0 | 5 verified, 5 fixed, 0 dismissed. Genre spec; both lanes held every question and read the whole document; each arrived with a git snapshot. Fixed: the safety copy could not take locks already held; a restore finished after a crash did not know which file to spare when pruning; the lock did not reach a second copy of the app (both lanes, one as an open question; now an SQLite lock, measured); contacts present in both databases got needless `creates_sent` rows; restored photos were not flushed to disk before `ready` went (a lane's open question). One open question resolved clean: `contact_photo_sources` stays as backed up, now said. No span: the whole document is new. |
| 2 | 2026-12-23 | 2 | 3 | 2 | 0 | 0 | 5 verified, 5 fixed, 0 dismissed; cap of 2 reached. Both lanes held every question and arrived with a git snapshot. Fixed: the sync lock reaches one process only (both lanes; claim narrowed, risk accepted in §6); a file answer never runs the daily copy's callback (lane's request to measure, confirmed); a photo the user chose is not protected at the next full list, as today; `ready` named one of the two backups pruning must spare; the safety copy could skip an unreadable photo that the swap then deleted. Two of the five landed on text loop 1 wrote: a calm cap. No lane has read these 5 fixes; the build is their reader. No span: the whole document is new. |
