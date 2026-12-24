<!-- ants-roadmap-format: 1 -->
<!-- Generated from the Ants Terminal roadmap store. Edit it with roadmap_log; hand edits are discarded by the next write. -->
<!-- ants-roadmap-id-high-water: CL=354 -->

# Contact List — Roadmap

Forward-looking work for Contact List. Status legend: 📋 planned · 🚧 in-progress ·
✅ shipped · 💭 considered. Each actionable bullet carries a stable `[CL-NNNN]` id.

See [DESIGN.md](DESIGN.md) for the architecture, data model, and the security /
efficiency / coding standards every item must comply with.

## 1.3.1 — Fixes from the 2026-12-12 full review

- ✅ [CL-0130] **Any web page can control the app through DNS rebinding, because the Host header is not checked.**
  Review type: Codebase.
  app.py:103 and config.py set no TRUSTED_HOSTS: Host evil.example:5002 got
  200 on /contacts, /contacts/export and /sync routes. DESIGN.md §6.3 trusts
  the loopback bind alone. Fix: TRUSTED_HOSTS = ['127.0.0.1', 'localhost'];
  reword §6.3 in the same commit. Proof test: Host evil.example:5002 gets
  400; 127.0.0.1:5002 gets 200.
  Severity: security. Batch: SEC-1.
  Resolved (2026-12-13): config.WEB_SECURITY sets TRUSTED_HOSTS to
  127.0.0.1 and localhost; a foreign Host gets 400. DESIGN §6.3 states
  the Host and Origin checks. Test: tests/test_security_headers.py
  TestHostCheck.
  **Layman:** A malicious website could read, change or delete every contact by pretending to be this app.
  Kind: security.
  Source: review-2026-12-12 RC-01; DESIGN §6.3 doc half.

- ✅ [CL-0131] **The session cookie is shared with every other program on 127.0.0.1.**
  Review type: Codebase.
  config.py:264 keeps the default cookie name session; cookies ignore ports,
  so another local server can read the signed CSRF token or overwrite it.
  Fix: SESSION_COOKIE_NAME = 'contact_list_session'; _check_csrf refuses an
  unsafe request with a foreign Origin. Proof test: cookie name checked; a
  POST with a foreign Origin gets 403.
  Severity: security. Batch: SEC-1.
  Resolved (2026-12-13): cookie renamed contact_list_session;
  _check_csrf refuses a foreign Origin or a Sec-Fetch-Site other than
  same-origin/none with 403. Test: TestSessionCookie.
  **Layman:** Another program on this computer could borrow the app's cookie to make changes, or lock you out of saving.
  Kind: security.
  Source: review-2026-12-12 RC-02.

- ✅ [CL-0132] **Any website can probe which contacts have photos, because responses carry no Cross-Origin-Resource-Policy.**
  Review type: Codebase.
  app.py:217 _security_headers sets no CORP header, so a foreign page can
  load /contacts/<id>/photo as an image and learn which ids have photos.
  Fix: add Cross-Origin-Resource-Policy: same-origin. Proof test: every
  response carries that header.
  Severity: security. Batch: SEC-1.
  Resolved (2026-12-13): every response carries
  Cross-Origin-Resource-Policy: same-origin. Test:
  TestCrossOriginResourcePolicy.
  **Layman:** A website could tell which of your contacts have photos.
  Kind: security.
  Source: review-2026-12-12 RC-05.

- ✅ [CL-0133] **The database file is readable by other users of the computer on source runs.**
  Review type: Codebase.
  db.py:14 creates contacts.db with the umask (probe: 0644); photos and
  token are 0600. Frozen builds keep it in the 0700 folder, so only source
  runs are exposed. Fix: os.chmod(DATABASE, 0o600) in init_db, best effort.
  Proof test: create_app on a scratch DB leaves it mode 0600.
  Severity: security. Batch: SEC-1.
  Resolved (2026-12-13): db._lock_db_file creates the database 0600 and
  tightens it and its -wal/-shm files at each start. Test:
  TestDatabaseFileMode.
  **Layman:** Other people with an account on this computer could read your contacts file.
  Kind: security.
  Source: review-2026-12-12 RC-09.

- ✅ [CL-0134] **Pillow is capped below 13.0, the release that fixes 42 known advisories.**
  Review type: Debt.
  requirements.txt:11 pins pillow>=12.0,<13.0 with no DESIGN §3 register
  row; pip-audit lists 42 advisories on 12.3.0, all fixed in 13.0.0. The
  suite passes on 13.0.0 (605). Fix: pillow>=13.0,<14.0; note it in §3.
  Proof test: pip-audit on a fresh venv reports no pillow advisory;
  tests/test_photos.py green.
  Severity: security. Batch: SEC-2.
  Resolved (2026-12-13): requirements.txt and DESIGN §3 pin
  pillow>=13.0,<14.0. pip-audit on a fresh CI venv reports no advisory;
  ./local-ci.sh green on Pillow 13.0.0 (3.12, 3.13, 3.14).
  **Layman:** The library that reads your photos has known security holes that a newer version closes, and the app is blocked from using it.
  Kind: security.
  Source: review-2026-12-12 DEP pillow; RC-07 context; DESIGN §3 (F166 part).

- ✅ [CL-0135] **A tiny image file can make the app use hundreds of MB of memory when a photo is saved.**
  Review type: Codebase.
  photos.py:87 generate_thumbnail: a 164 KB 13000x13000 PNG passes the size
  and magic checks; Pillow only warns, RSS rose 160 MB. The thumbnails spec
  §6 (:263-265) wrongly says Pillow raises. Fix: refuse width*height over a
  set limit before decode; correct the spec. Proof test: that PNG raises
  ValueError without load() being called.
  Severity: security. Batch: SEC-2.
  Resolved (2026-12-13): photos.MAX_DECODE_PIXELS (40 M px) is checked
  from the header before decode; thumbnails spec §6 corrected. Test:
  tests/test_photos.py TestDecompressionBomb.
  **Layman:** A small booby-trapped picture could make the app swallow a lot of memory.
  Kind: security.
  Source: review-2026-12-12 RC-07; spec doc half.

- ✅ [CL-0136] **A from-source install never upgrades the web server and other libraries that have security fixes.**
  Review type: Debt.
  run.sh:54 runs pip install -r without --upgrade and the floors in
  requirements.txt are below the fixed versions (werkzeug 3.1.9, urllib3
  2.8, pyasn1 0.6.5, certifi 2026.10.18), so an old venv keeps the holes.
  Fix: raise the floors, or have run.sh upgrade only-if-needed. Proof test:
  pip-audit clean on a venv run.sh upgraded from the old one.
  Severity: security. Batch: SEC-2.
  Resolved (2026-12-13): run.sh syncs with --upgrade --upgrade-strategy
  eager each launch, showing pip output only on failure. Proved on a
  scratch venv: werkzeug 3.1.8, urllib3 2.7.0, pyasn1 0.6.4 kept by the
  old run.sh, upgraded by the new one; pip-audit clean.
  **Layman:** Running the app from its source keeps old, vulnerable copies of the libraries it relies on.
  Kind: security.
  Source: review-2026-12-12 DEP werkzeug, urllib3, pyasn1, oauthlib, certifi.

- ✅ [CL-0137] **The dev-only npm lockfile carries a critical and a moderate advisory.**
  Review type: Debt.
  package-lock.json: cross-spawn 7.0.6 (critical, Windows command injection)
  and @eslint/config-array via minimatch (moderate); npm audit says a fix is
  available. Nothing ships. Fix: npm update, commit package-lock.json. Proof
  test: npm audit exits 0 and scripts/gate.sh js passes.
  Severity: security. Batch: SEC-2.
  Resolved (2026-12-13): npm update refreshed package-lock.json; npm
  audit reports 0 vulnerabilities and scripts/gate.sh js passes.
  **Layman:** A developer tool used only for checking the code has known holes with an easy update.
  Kind: security.
  Source: review-2026-12-12 DEP cross-spawn, eslint/minimatch.

- ✅ [CL-0138] **.gitignore does not cover Google key downloads or exported contact files.**
  Review type: Codebase.
  .gitignore:12 ignores only credentials.json, token.json and contacts.db*;
  client_secret_<id>.json (Google's download name), *.vcf, *.csv and other
  *.db files are not ignored, and none is tracked today. Fix: add
  client_secret*.json, *.db, *.db-*, *.vcf, *.csv. Proof test: a test
  running git check-ignore -q on those names.
  Severity: security. Batch: SEC-2.
  Resolved (2026-12-13): .gitignore adds client_secret*.json, *.db,
  *.db-*, *.vcf, *.csv; no tracked file matches. Test:
  tests/test_gitignore.py.
  **Layman:** A Google key or an exported contacts file could be committed and published by accident.
  Kind: security.
  Source: review-2026-12-12 02 lane G (.gitignore:12).

- ✅ [CL-0139] **CSV export does not quote fields, so a semicolon-splitting spreadsheet can see a formula.**
  Review type: Codebase.
  routes/import_export.py:52: a contact named x;=1+1 exports unquoted, and a
  spreadsheet splitting on ; starts a cell =1+1 that _csv_safe never saw.
  Fix: csv.writer(buf, quoting=csv.QUOTE_ALL). Proof test: exporting that
  contact gives a line containing "x;=1+1".
  Severity: security. Batch: SEC-3.
  Resolved (2026-12-22): shipped in e2faaef: the CSV export quotes every
  field.
  **Layman:** A booby-trapped contact name could run a spreadsheet formula when an export is opened.
  Kind: security.
  Source: review-2026-12-12 RC-06.

- ✅ [CL-0140] **The CSV formula-injection guard is only half tested: tab and CR leaders can be removed unnoticed.**
  Review type: Test.
  tests/test_import_export.py:13-36 (guard at routes/import_export.py:83):
  cutting _CSV_FORMULA_LEADERS to ('=','@') still passes the class.
  Untested: tab, CR, '+cmd', '-cmd|x', None, ''. Fix: one parametrized test
  with those cases. Proof test: it fails when tab or CR is removed from the
  tuple (mutation run).
  Severity: security. Batch: SEC-3.
  Resolved (2026-12-22): shipped in e2faaef: the formula guard tests
  cover the tab and CR leaders.
  **Layman:** The check that stops a hostile name running as a spreadsheet formula could be broken without any test noticing.
  Kind: audit-fix.
  Source: review-2026-12-12 RT-05.

- ✅ [CL-0141] **The Google sign-in listener uses the name "localhost" instead of 127.0.0.1.**
  Review type: Codebase.
  google_auth.py:33 calls run_local_server with default host='localhost';
  RFC 8252 §8.3 advises against it and the app binds 127.0.0.1 for that
  reason (CL-0021). Fix: run_local_server(host='127.0.0.1', port=0, ...).
  Proof test: with InstalledAppFlow patched, google_auth.main() passes
  host='127.0.0.1'.
  Severity: security. Batch: SEC-3.
  Resolved (2026-12-22): shipped in e2faaef: the sign-in listener uses
  127.0.0.1.
  **Layman:** The Google sign-in step listens on a name another program could claim, rather than the fixed local address.
  Kind: security.
  Source: review-2026-12-12 RC-03 (localhost part); 02 lane E.

- ✅ [CL-0142] **A non-ASCII CSRF token gives an error page instead of "Forbidden".**
  Review type: Codebase.
  app.py:110 compares str tokens with hmac.compare_digest; POST /contacts
  with _csrf_token=é returned 500 (TypeError). Fix: compare token.encode()
  with expected.encode(). Proof test: that POST returns 403.
  Severity: bug. Batch: SEC-1.
  Resolved (2026-12-13): the CSRF compare runs on bytes, so a non-ASCII
  token gets 403. Test: TestMalformedCsrfToken.
  **Layman:** A malformed request crashes instead of being politely refused.
  Kind: fix.
  Source: review-2026-12-12 RC-21 (app.py:110).

- ✅ [CL-0143] **Google sign-in in the Linux download may fail to open the browser and hides the link.**
  Review type: Codebase.
  routes/sync.py:65 runs the auth child with the bundle's LD_LIBRARY_PATH;
  google_auth.py:33 opens the browser through stdlib webbrowser, the path
  browser.py says dies on a symbol-lookup error; output is captured, so the
  URL is hidden. Fix: open_browser=False plus browser.open_url. Proof test:
  frozen-Linux unit test asserts browser.open_url is used.
  Severity: bug. Batch: SEC-3.
  Resolved (2026-12-22): shipped in e2faaef: the frozen app opens the
  sign-in page through browser.open_url.
  **Layman:** On the Linux download, signing in to Google may fail with nothing on screen to explain it.
  Kind: fix.
  Source: review-2026-12-12 RC-03; 02 lane E (google_auth.py:33).

- ✅ [CL-0144] **A CSV between about 500 KB and the 1 MiB limit previews fine, then fails with a bare 413 on Import.**
  Review type: Codebase.
  config.py:254-259 leaves Flask's MAX_FORM_MEMORY_SIZE at 500000, which
  caps the csv_text field even as multipart; app.py has no 413 handler. Fix:
  set it above MAX_IMPORT_BYTES (2x for CRLF) and add a friendly 413
  handler. Proof test: upload a ~900 KB CSV then POST
  /contacts/import/apply; expect 200 and rows imported.
  Severity: bug. Batch: BUG-1.
  Resolved (2026-12-22): MAX_FORM_MEMORY_SIZE in config.WEB_SECURITY
  fits the re-posted CSV; a 413 renders error.html. Test:
  tests/test_import_routes.py TestImportFixes.
  **Layman:** Importing a medium-sized spreadsheet looks fine at first, then fails with an error at the last step.
  Kind: fix.
  Source: review-2026-12-12 RC-11; RC-F (import.html:38); CL-0097 missed case.

- ✅ [CL-0145] **Import merges a different person who shares a name into an existing contact.**
  Review type: Codebase.
  models.py:1157 _find_import_match falls back to a name match even when the
  row has an email; importing John Smith <john2@y.com> updated the John
  Smith <john1@x.com> contact and dropped john2. Spec import-export §2.5
  allows the name match only without an email. Fix: name match only when
  email is empty. Proof test: the second import returns created.
  Severity: bug. Batch: BUG-1.
  Resolved (2026-12-22): _find_import_match uses the name only when the
  row has no usable email. Tests: tests/test_import.py.
  **Layman:** Importing a list can merge two different people who share a name and lose one person's details.
  Kind: fix.
  Source: review-2026-12-12 RC-12.

- ✅ [CL-0146] **Import can push a contact past the 50 custom-field limit, after which its edits are refused.**
  Review type: Codebase.
  models.py:1232 _fill_existing adds every new field; a contact with 50
  fields reached 51 and the edit form then answered 400. Fix: trim to the
  room left and warn about what was dropped, as _import_rows does for one
  row. Proof test: after that import the contact has 50 fields and the
  summary carries a warning.
  Severity: bug. Batch: BUG-1.
  Resolved (2026-12-22): _fill_existing stops at MAX_CUSTOM_FIELDS and
  import_contact returns the dropped count. Test:
  tests/test_import_routes.py TestImportFixes.
  **Layman:** Importing can overfill a contact so you can no longer save changes to it.
  Kind: fix.
  Source: review-2026-12-12 RC-16; extends CL-0118.

- ✅ [CL-0147] **Import stores emails and phones without the form's checks or formatting.**
  Review type: Codebase.
  models.py:1123-1131 and importer.py:138-139 store values as typed: email
  'a@b.com; c@d.com' was kept, and saving that contact then fails 400;
  phones skip format_phone. Fix: apply the form's email/phone checks and
  format_phone; a bad value becomes Email 2/Phone 2 with a warning. Proof
  test: that row imports, warns, and its edit form saves unchanged.
  Severity: bug. Batch: BUG-1.
  Resolved (2026-12-22): imports call validate_core_fields; a refused
  value moves to a numbered field, or is reported as not saved. Test:
  tests/test_import_routes.py TestImportFixes.
  **Layman:** Imported contacts can hold an email the app itself rejects, so you can't save them without fixing it first.
  Kind: fix.
  Source: review-2026-12-12 RC-18 (models.py:1131); VD-03.

- ✅ [CL-0148] **A CSV contact type of "Company" is silently imported as a person.**
  Review type: Codebase.
  importer.py:154 compares the type case-sensitively: 'Company' became
  individual, 'company' became company. Spec §2.5 promises a warning for a
  coerced type; none exists. Fix: compare type_val.strip().lower() and warn
  on coerced types. Proof test: apply_mapping with 'Company' gives company;
  an unknown type gives a warning.
  Severity: bug. Batch: BUG-1.
  Resolved (2026-12-22): Type is compared in lower case and
  apply_mapping returns the unknown types. Tests:
  tests/test_importer.py, tests/test_import_routes.py TestImportFixes.
  **Layman:** Companies in an imported spreadsheet can be filed as people without notice.
  Kind: fix.
  Source: review-2026-12-12 RC-18 (importer.py:154); 04/RR-47.

- ✅ [CL-0149] **Submitting the same import twice at once creates duplicate contacts.**
  Review type: Codebase.
  models.py:1133 runs _find_import_match before its write transaction; two
  threads importing the same 400 rows left 472 contacts. Spec §2.7 says
  create-or-update is atomic. Fix: BEGIN IMMEDIATE before the match lookup.
  Proof test: two concurrent import_contact loops over the same 400 rows
  leave 400 contacts.
  Severity: bug. Batch: BUG-1.
  Resolved (2026-12-22): import_contact matches and writes inside one
  BEGIN IMMEDIATE transaction. Tests: tests/test_import.py.
  **Layman:** Double-clicking Import can create the same people twice.
  Kind: fix.
  Source: review-2026-12-12 RC-24 (models.py:1134).

- ✅ [CL-0150] **Folded vCard text can produce a false "card had no usable name" warning.**
  Review type: Codebase.
  routes/import_export.py:115 _count_vcard_blocks counts raw BEGIN:VCARD
  lines; a folded NOTE continuation ' BEGIN:VCARD tail' counted 2 blocks
  against 1 parsed. Fix: have vcard.parse return the dropped count. Proof
  test: importing that file shows no skipped-card warning.
  Severity: bug. Batch: BUG-1.
  Resolved (2026-12-22): vcard.count_cards counts unfolded lines,
  simpler than having parse return the count. Test:
  tests/test_import_routes.py TestImportFixes.
  **Layman:** The import summary can claim a card was skipped when nothing was.
  Kind: fix.
  Source: review-2026-12-12 RC-24 (routes/import_export.py:115).

- ✅ [CL-0151] **vCard 4.0 phone numbers keep a "tel:" prefix that the form then rejects.**
  Review type: Codebase.
  vcard.py:352: TEL;VALUE=uri:tel:+1-555-555-5555;ext=12 is stored as
  tel:+1-555-555-5555;ext=12, which _PHONE_RE rejects, so editing that
  contact fails. Fix: strip a leading tel: and turn ;ext= into an accepted
  form (or a custom field). Proof test: vcard.parse of that card yields a
  phone the form accepts.
  Severity: bug. Batch: BUG-2.
  Resolved (2026-12-22): vcard._split_tel_uri strips tel: and keeps ext=
  as a Phone extension field. Test: tests/test_vcard.py TestParse.
  **Layman:** Phone numbers from some newer address-book files arrive in a form the app then refuses to save.
  Kind: fix.
  Source: review-2026-12-12 RC-18 (vcard.py:352).

- ✅ [CL-0152] **A vCard with an unusual CHARSET crashes the import with an error page.**
  Review type: Codebase.
  vcard.py:241 decodes QUOTED-PRINTABLE with the named charset; CHARSET=idna
  raised UnicodeError and POST /contacts/import returned 500. Spec §6 says
  malformed files never 500. Fix: catch (LookupError, UnicodeError) and fall
  back to UTF-8. Proof test: vcard.parse of that card returns one contact;
  the upload shows the summary.
  Severity: bug. Batch: BUG-2.
  Resolved (2026-12-22): _decode_quoted_printable falls back to UTF-8 on
  any charset that cannot decode the value. Test: tests/test_vcard.py
  TestQuotedPrintable.
  **Layman:** Importing a slightly unusual contacts file can show an error page.
  Kind: fix.
  Source: review-2026-12-12 RC-21 (vcard.py:241).

- ✅ [CL-0153] **A vCard organisation with a department keeps a stray semicolon.**
  Review type: Codebase.
  vcard.py:339: ORG:Acme;Sales is stored as 'Acme;Sales'. Fix: split with
  _split_structured and join the non-empty parts with ', '. Proof test:
  parsing that card gives organization 'Acme, Sales'.
  Severity: bug. Batch: BUG-2.
  Resolved (2026-12-22): vcard._join_structured joins the ORG parts, as
  it does ADR. Test: tests/test_vcard.py TestStandardPropertyImport.
  **Layman:** Company names from some contact files show a stray semicolon.
  Kind: fix.
  Source: review-2026-12-12 RC-24 (vcard.py:339).

- ✅ [CL-0154] **Searching for a phone number the way it was typed finds nothing.**
  Review type: Codebase.
  models.py:210 matches phone LIKE ?; a number saved as 082 123 4567 is
  stored +27 82 123 4567, so 0821234567, 082 123 4567 and +27821234567 all
  found 0. README and DESIGN promise phone search. Fix: when the query
  parses as a phone, also match contact_lookup.phone_key. Proof test:
  searching 0821234567 returns the contact.
  Severity: bug. Batch: BUG-2.
  Resolved (2026-12-22): search text without letters that reads as a
  phone also matches contact_lookup.phone_key. Test:
  tests/test_models.py TestLookupKeys.
  **Layman:** Typing a phone number into search does not find the person you saved with it.
  Kind: fix.
  Source: review-2026-12-12 VD-01.

- ✅ [CL-0155] **A very long search makes the list page crash.**
  Review type: Codebase.
  models.py:204: GET /contacts?q=<60000 chars> returned 500 (LIKE pattern
  too complex). Fix: cut q to a set length (e.g. 200) in the route or
  _build_contact_query. Proof test: that GET returns 200.
  Severity: bug. Batch: BUG-2.
  Resolved (2026-12-22): the route cuts the search text to
  _MAX_SEARCH_LEN. Test: tests/test_routes.py.
  **Layman:** A very long search text crashes the contacts page.
  Kind: fix.
  Source: review-2026-12-12 RC-26 (models.py:204).

- ✅ [CL-0156] **Accented names in a different case are not matched as duplicates or by search.**
  Review type: Codebase.
  models.py:378 (find_duplicates), :1159 (import match) and :210 (search)
  rely on NOCASE/LIKE, which fold ASCII only: with Élodie stored,
  find_duplicates('élodie') and search 'élod' found nothing. Fix: store a
  casefold() name key in contact_lookup (migration) and compare on it. Proof
  test: find_duplicates(db, 'élodie') warns about Élodie.
  Severity: bug. Batch: BUG-2.
  Resolved (2026-12-22): contact_lookup.name_key (migration 013) serves
  search, both duplicate finders and the import match. Test:
  tests/test_models.py TestLookupKeys.
  **Layman:** Names with accents are missed when typed in a different case.
  Kind: fix.
  Source: review-2026-12-12 RC-26 (models.py:378).

- ✅ [CL-0157] **Editing a contact whose synced custom value is over 500 characters gives an error page.**
  Review type: Codebase.
  models.py:872 refuses custom values over 500 chars and
  routes/contacts.py:472 does not catch the ValueError: saving such a
  contact unchanged gave 500. CL-0115 covered core fields only. Fix: allow
  an unchanged stored value; other overruns become a form error. Proof test:
  unchanged POST gives 302; a new 600-char value gives 400.
  Severity: bug. Batch: BUG-3.
  Resolved (2026-12-22): an unchanged over-long custom value saves; any
  other overrun is a form error. Test:
  tests/test_save_and_merge_limits.py TestLongCustomValue.
  **Layman:** Some contacts brought in from Google cannot be edited at all; saving shows an error page.
  Kind: fix.
  Source: review-2026-12-12 RC-15; extends CL-0115.

- ✅ [CL-0158] **Line breaks are counted twice, so a note just under the limit is refused.**
  Review type: Codebase.
  routes/contacts.py:144 validate_core_fields measures the browser's CRLF
  text: a 1999-char note with 19 breaks measured 2018 and was refused. Used
  by the form and merge. Fix: normalise \r\n to \n on notes before the
  checks and before storing. Proof test: validate_core_fields with that note
  returns no error.
  Severity: bug. Batch: BUG-3.
  Resolved (2026-12-22): notes are stored with single line breaks and
  counted that way, in the form, merge and import. Test:
  tests/test_save_and_merge_limits.py TestNotesLineBreaks.
  **Layman:** A long note that fits the limit on screen is rejected when you save it.
  Kind: fix.
  Source: review-2026-12-12 RC-18 (CRLF part).

- ✅ [CL-0159] **Merge refuses a long Google-synced name or note that the edit form accepts.**
  Review type: Codebase.
  routes/merge.py:149 calls validate_core_fields with no stored row, so
  CL-0115's exemption for stored uncapped values does not apply. Read, not
  run. Fix: pass the row the chosen value came from as stored. Proof test:
  two contacts, one with a 2500-char note set by SQL; merging with that note
  succeeds.
  Severity: bug. Batch: BUG-3.
  Resolved (2026-12-22): merge accepts an over-long core or custom value
  that any merged contact holds. Test:
  tests/test_save_and_merge_limits.py TestMergeLongValues.
  **Layman:** Merging two contacts fails if one has a very long note that came from Google.
  Kind: fix.
  Source: review-2026-12-12 RC-18 (routes/merge.py:149).

- ✅ [CL-0160] **A zero-padded very long id still crashes bulk delete.**
  Review type: Codebase.
  routes/contacts.py:116 selected_ids: int() of '0'*5000+'1' hits Python's
  4300-digit limit (leading zeros count); POST /contacts/bulk-delete
  returned 500. The earlier length-guard fix missed this. Fix:
  int(v.lstrip('0') or '0') after the guard. Proof test:
  selected_ids(['0'*5000+'1']) == [1] and the POST redirects.
  Severity: bug. Batch: BUG-3.
  Resolved (2026-12-22): leading zeros are removed before the length
  check. Test: tests/test_save_and_merge_limits.py TestTamperedIds.
  **Layman:** A tampered request can crash the delete action.
  Kind: fix.
  Source: review-2026-12-12 RC-21 (routes/contacts.py:116).

- ✅ [CL-0161] **A huge contact id in a merge request gives an error page.**
  Review type: Codebase.
  routes/merge.py:139: loser_id of 30 nines returned 500 (OverflowError
  converting to SQLite INTEGER). Fix: parse ids with selected_ids (bounded)
  and refuse the request when the count changes. Proof test: that POST
  redirects with "Invalid merge request".
  Severity: bug. Batch: BUG-3.
  Resolved (2026-12-22): merge/apply refuses any impossible or repeated
  id, and an address with one is a 404. Test:
  tests/test_save_and_merge_limits.py TestTamperedIds.
  **Layman:** A tampered request can crash the merge page.
  Kind: fix.
  Source: review-2026-12-12 RC-24 (routes/merge.py:139).

- ✅ [CL-0162] **Merging silently drops tags past 50.**
  Review type: Codebase.
  routes/merge.py:121: _normalize_tags of 60 tags returns 50 and the preview
  says nothing, while too many custom fields refuse the merge (CL-0118).
  Fix: warn or refuse when the tag union exceeds MAX_TAGS. Proof test: two
  contacts with 30 distinct tags each; the merge preview shows a warning.
  Severity: bug. Batch: BUG-3.
  Resolved (2026-12-22): the merge page names the tags past the limit.
  Test: tests/test_save_and_merge_limits.py TestMergeTagLimit.
  **Layman:** Merging two contacts with many tags quietly loses some tags.
  Kind: fix.
  Source: review-2026-12-12 RC-24 (routes/merge.py:121).

- ✅ [CL-0163] **The duplicate-name note after a successful save is shown in the red error style.**
  Review type: Codebase.
  routes/contacts.py:395 flashes the note as category error;
  style.css:311-320 has only .flash-success and .flash-error. Fix: add a
  .flash-warning style with theme colours and use it here. Proof test:
  saving a contact with a duplicate name renders flash-warning, not
  flash-error.
  Severity: bug. Batch: BUG-3.
  Resolved (2026-12-22): the note uses the new flash-warning style, with
  colours in every theme. Test: tests/test_save_and_merge_limits.py.
  **Layman:** After saving, a harmless note appears in red as if something failed.
  Kind: review-fix.
  Source: review-2026-12-12 04/RR-24.

- ✅ [CL-0164] **A locked photo file turns a successful merge or delete into an error page.**
  Review type: Codebase.
  routes/merge.py:206 and routes/contacts.py:496, 510 call
  photos.delete_photo after commit; it catches only FileNotFoundError, so a
  PermissionError gave 500 after the change worked. Fix: catch and log
  OSError there. Proof test: with delete_photo raising PermissionError,
  merge/apply redirects with the success flash.
  Severity: bug. Batch: BUG-4.
  Resolved (2026-12-22): a photo file that cannot be deleted is logged;
  the page works. Tests: tests/test_storage_safety.py.
  **Layman:** After merging or deleting, an error page can appear even though the change worked.
  Kind: fix.
  Source: review-2026-12-12 RC-24 (routes/merge.py:206); missed case of closed-data.md row.

- ✅ [CL-0165] **A failed thumbnail write keeps showing the old picture.**
  Review type: Codebase.
  photos.py:187 _write_thumbnail: when the write fails, avatar_filename
  (:234) still prefers the old <id>_thumb file of the same extension (probe:
  red stayed after saving blue). The docstring's fallback claim is false.
  Fix: remove the existing thumbnail on failure. Proof test: after the
  failed write the avatar served is the new picture.
  Severity: bug. Batch: BUG-4.
  Resolved (2026-12-22): the old thumbnail is removed on any failure, or
  passed over by age. Tests: tests/test_storage_safety.py.
  **Layman:** If saving a small version of a photo fails, the old photo keeps showing.
  Kind: fix.
  Source: review-2026-12-12 RC-25 (photos.py:187).

- ✅ [CL-0166] **The old photo file is deleted before the database records the new one.**
  Review type: Codebase.
  photos.py:216 save_photo deletes the old-extension file before
  routes/contacts.py:328-339 runs set_contact_photo; if that fails, the row
  names a missing file. Read, not run. Fix: delete the old file after the
  database commit. Proof test: with set_contact_photo raising, the old photo
  still exists and still shows.
  Severity: bug. Batch: BUG-4.
  Resolved (2026-12-22): the old photo is removed after the commit that
  names the new one. Tests: tests/test_storage_safety.py.
  **Layman:** A failed photo change can leave a contact pointing at a picture that is gone.
  Kind: fix.
  Source: review-2026-12-12 RC-25 (photos.py:216).

- ✅ [CL-0167] **Two copies starting together on a new database can crash on start-up.**
  Review type: Codebase.
  db.py:63 and models.py:153: two processes running create_app on a fresh DB
  failed 3 of 8 trials (UNIQUE constraint on schema_version, database is
  locked). Fix: run the migration loop inside BEGIN IMMEDIATE, re-reading
  schema_version (or INSERT OR IGNORE). Proof test: a schema_version row
  inserted after applied is read still lets init_db finish.
  Severity: bug. Batch: BUG-4.
  Resolved (2026-12-22): migrations run in one locked transaction; a
  busy WAL switch is tolerated. Tests: tests/test_storage_safety.py.
  **Layman:** Starting the app twice at the same moment on a fresh install can make one copy crash.
  Kind: fix.
  Source: review-2026-12-12 RC-23 (db.py:63).

- ✅ [CL-0168] **Changing the phone region can leave duplicate detection stale with no retry.**
  Review type: Codebase.
  settings.py:147-156 commits the new region before
  models.rebuild_phone_keys runs; if the rebuild fails, re-saving the same
  region skips it (:149). Read, not run. Fix: do the upsert and the rebuild,
  including its read, in one write transaction. Proof test: with
  rebuild_phone_keys raising, the region setting is unchanged.
  Severity: bug. Batch: BUG-4.
  Resolved (2026-12-22): the region and the rebuilt keys share one
  transaction. Tests: tests/test_storage_safety.py.
  **Layman:** After a failed region change, duplicate-number warnings can stay wrong until something else triggers a rebuild.
  Kind: fix.
  Source: review-2026-12-12 RC-17.

- ✅ [CL-0169] **The Google sign-in file is rewritten in place, so a failed write wipes the sign-in.**
  Review type: Codebase.
  config.py:57 write_private_text opens with O_TRUNC then writes
  (token.json, via google_sync.py:156 and google_auth.py:36); a failing
  write left 0 bytes, so Disconnect can no longer revoke. Fix: write a 0600
  temp file in the same folder, fsync, os.replace. Proof test: make the
  write fail after open; the old content is intact.
  Severity: bug. Batch: BUG-4.
  Resolved (2026-12-22): the token goes to a temp file, then replaces
  the old one. Tests: tests/test_storage_safety.py.
  **Layman:** A crash or full disk while saving can silently disconnect Google.
  Kind: fix.
  Source: review-2026-12-12 RC-04 (lanes A, D).

- ✅ [CL-0170] **An empty CONTACT_LIST_DB setting silently uses a throwaway database.**
  Review type: Codebase.
  config.py:243: with CONTACT_LIST_DB set but empty, Config.DATABASE is ''
  and SQLite opens a new temporary database for each connection, so contacts
  vanish. Fix: os.environ.get('CONTACT_LIST_DB') or the default path. Proof
  test: with the variable empty, Config.DATABASE is the default path.
  Severity: bug. Batch: BUG-4.
  Resolved (2026-12-22): an empty CONTACT_LIST_DB means the default
  database. Tests: tests/test_storage_safety.py.
  **Layman:** A blank setting makes the app forget every contact you add.
  Kind: fix.
  Source: review-2026-12-12 RC-23 (config.py:243).

- ✅ [CL-0171] **Two syncs at once create the same contacts twice on Google.**
  Review type: Codebase.
  google_sync.py:241 has no lock and the create loop (:652-664) trusts a
  stale snapshot: a contact linked meanwhile was created again, its
  google_id overwritten. Fix: a module lock around sync_contacts (flash "A
  sync is already running"); skip rows already linked. Proof test: a stale
  list sends no create; a second /sync/start is refused.
  Severity: bug. Batch: BUG-5.
  Resolved (2026-12-22): a module lock refuses a second sync; linked
  rows are skipped. Tests: tests/test_sync_robustness.py.
  **Layman:** Pressing Sync twice, or from two tabs, can put duplicate copies of your contacts into Google.
  Kind: fix.
  Source: review-2026-12-12 RC-13.

- ✅ [CL-0172] **A company created in the app turns into a person after it syncs back from Google.**
  Review type: Codebase.
  google_sync.py:543-548 pushes no organizations, and the classifier at :876
  sets individual when Google's echo has a name but no organization. Fix: in
  the update branch keep the local type when Google's copy has no
  organizations; record the rule in sync spec §6. Proof test: _upsert_person
  with a names-only person keeps a linked company as company.
  Severity: bug. Batch: BUG-5.
  Resolved (2026-12-22): a linked company keeps its type unless Google
  names an organization the app does not hold. Tests:
  tests/test_sync_robustness.py.
  **Layman:** A company you add in the app becomes a person after the next Google sync.
  Kind: fix.
  Source: review-2026-12-12 RC-14; spec §6.

- ✅ [CL-0173] **Deleting a contact while a sync runs brings it back, or crashes the sync.**
  Review type: Codebase.
  google_sync.py:639-645 sends a dirty row whose contact is gone to the
  update path: Google-wins re-inserted it; the no-time and get-error paths
  raised a FOREIGN KEY error (:694, :707, :738), so /sync/start returned 500
  and the baseline never saved. Fix: skip a dirty row with no current
  contact. Proof test: all three paths, no re-create and no exception.
  Severity: bug. Batch: BUG-5.
  Resolved (2026-12-22): a contact gone since the start is skipped in
  the pull and the push; one in-flight case is CL-0295. Tests:
  tests/test_sync_robustness.py.
  **Layman:** Deleting a contact during a sync can bring it back or make the sync fail.
  Kind: fix.
  Source: review-2026-12-12 RC-25 (google_sync.py:707); verifier new case.

- ✅ [CL-0174] **A slow server can overrun the 30-second photo download limit.**
  Review type: Codebase.
  google_sync.py:784-787 checks the deadline only between resp.read() calls;
  a server sending a byte every 0.5 s blocked one read 6 s past a 1 s
  budget. Fix: read with resp.read1() so the deadline is checked between
  socket reads, or shrink the socket timeout. Proof test: a local trickle
  server with a 1 s budget raises TimeoutError within about 1.5 s.
  Severity: bug. Batch: BUG-5.
  Resolved (2026-12-22): the download uses read1, so the deadline is
  checked per socket read. Tests: tests/test_sync_robustness.py.
  **Layman:** A slow photo download can stall a sync far longer than intended.
  Kind: fix.
  Source: review-2026-12-12 RC-25 (google_sync.py:787).

- ✅ [CL-0175] **A long list of names in the sync report can make the report vanish.**
  Review type: Codebase.
  routes/sync.py:125-130 flashes every no_time_google name; 300 names made a
  5458-byte session cookie, past the 4093 browsers keep, so the report is
  dropped. Unlikely (about 220 names). Fix: name the first 10 and add "and N
  more" (full list to the log). Proof test: 300 names keep Set-Cookie under
  4093 bytes and the flash says "and 290 more".
  Severity: bug. Batch: BUG-5.
  Resolved (2026-12-22): ten names at most, 40 characters each; the log
  has them all. Tests: tests/test_sync_robustness.py.
  **Layman:** After a very large sync, the summary of what happened may not appear.
  Kind: fix.
  Source: review-2026-12-12 RC-25 (routes/sync.py:129).

- ✅ [CL-0176] **A test sends a real request to Google's sign-out server on every run.**
  Review type: Test.
  tests/test_hardening.py:648 (disconnect during an outage) patches only
  Credentials.refresh, so the revoke reaches oauth2.googleapis.com. Fix:
  patch urllib.request.urlopen as its siblings do; assert the call. Proof
  test: a recording urlopen sees one revoke call; before the fix a socket
  guard sees a real lookup.
  Severity: bug. Batch: BUG-5.
  Resolved (2026-12-22): the revoke call is patched and asserted. Tests:
  tests/test_hardening.py.
  **Layman:** One test quietly contacts Google every time the tests run; it should stay on this computer.
  Kind: audit-fix.
  Source: review-2026-12-12 RT-01.

- ✅ [CL-0177] **A tray that fails after it starts leaves the app running with no icon and no browser tab.**
  Review type: Codebase.
  tray.py:80-83 _on_ready runs in pystray's setup thread; a raise there
  never reaches run_tray (:98), so launcher.py:204-223's fallback that opens
  the page never fires. Not the CL-0095 no-host case. Fix: catch in
  _on_ready, icon.stop(), re-raise from run_tray. Proof test: a fake Icon
  whose setup raises makes run_tray raise.
  Severity: bug. Batch: BUG-6.
  Resolved (2026-12-22): an error in the setup callback is raised from
  run_tray. The Linux backend drops it first: CL-0296. Tests:
  tests/test_launch_failures.py.
  **Layman:** If the tray icon breaks while starting, the app runs invisibly with no way to reach it.
  Kind: fix.
  Source: review-2026-12-12 02 lane E (silent tray failure); related CL-0095.

- ✅ [CL-0178] **A lost port race or a refused port ends the app silently.**
  Review type: Codebase.
  launcher.py:141-151 wraps make_server in except Exception, but a taken
  port raises SystemExit(1); on a windowed frozen build nothing is logged,
  and the comment at :143-147 says it is caught. Fix: catch (Exception,
  SystemExit), log, return 1; fix the comment. Proof test: make_server
  raising SystemExit(1) makes main() return 1 and log.
  Severity: bug. Batch: BUG-6.
  Resolved (2026-12-22): SystemExit is caught, logged and returns 1.
  Tests: tests/test_launch_failures.py.
  **Layman:** If the port is taken at the wrong moment, the app quits without saying why.
  Kind: fix.
  Source: review-2026-12-12 RC-22; 02 lane E (launcher.py:149).

- ✅ [CL-0179] **A managed start on a busy default port opens a browser, which the spec says managed starts never do.**
  Review type: Codebase.
  launcher.py:105-118 opens the page on hand-off even with LWSM_MANAGED=1;
  tray-delivery spec INV-9 says a managed start opens no browser, INV-5 says
  the hand-off does. Recommend INV-9 wins: skip the open when managed, and
  note it in the spec. Proof test: LWSM_MANAGED=1, port busy, no PORT: no
  open_url call.
  Severity: bug. Batch: BUG-6.
  Resolved (2026-12-22): a managed hand-off prints the address and opens
  nothing; the spec says so. Tests: tests/test_launch_failures.py.
  **Layman:** When a process manager starts the app, a browser tab can pop up that should not.
  Kind: fix.
  Source: review-2026-12-12 02 lane E (launcher.py:117).

- ✅ [CL-0180] **run.sh deletes a working venv before it knows the rebuild will work.**
  Review type: Codebase.
  run.sh:14-20, :29: on the one-time rebuild (old-style venv or dead base
  Python) it removes venv/ first; with the package index down the install
  failed and the app could not start. The message at :18 also misnames the
  dead-interpreter case. Fix: move to venv.old, restore on failure; reword
  :18. Proof test: stub-index shell test keeps a runnable venv/.
  Severity: bug. Batch: BUG-6.
  Resolved (2026-12-22): the old venv is kept as venv.old until the
  rebuild works. Tests: tests/test_launch_failures.py.
  **Layman:** A failed update while offline can leave the app unable to start from source.
  Kind: fix.
  Source: review-2026-12-12 RC-26; 02 lane E (run.sh:19); 04/RR-60.

- ✅ [CL-0181] **Launcher tests break when PORT is set in the shell, and leak PYSTRAY_BACKEND to later tests.**
  Review type: Test.
  tests/test_packaging.py:46, 61, 89, 102 fail under PORT=5555;
  launcher.main (launcher.py:136) leaves PYSTRAY_BACKEND set for later
  tests, also via test_port.py and two other launcher test files. Fix: a
  conftest autouse fixture delenv-ing PORT, CONTACT_LIST_PORT, LWSM_MANAGED,
  PYSTRAY_BACKEND. Proof test: a PORT=5555 run.
  Severity: bug. Batch: BUG-6.
  Resolved (2026-12-22): conftest clears the four variables. Proof: a
  run with all four set. Tests: the launcher test files.
  **Layman:** Some tests fail or affect other tests depending on settings in the shell that runs them.
  Kind: audit-fix.
  Source: review-2026-12-12 RT-03, RT-04.

- ✅ [CL-0182] **A leftover PYTEST_ADDOPTS can narrow the tests yet still record a full pass.**
  Review type: Codebase.
  local-ci.sh:139 appends to an inherited PYTEST_ADDOPTS and :207-209 then
  record the tree as fully tested for pre-push; with -k vcard 44 ran and 561
  were deselected, exit 0. Fix: replace the inherited value, or refuse to
  record a pass when it was set. Proof test: run the leg with
  PYTEST_ADDOPTS=-k nothing; no pass is recorded.
  Severity: bug. Batch: BUG-7.
  Resolved (2026-12-22): the inherited value is replaced. Tests:
  tests/test_ci_scripts.py.
  **Layman:** The pre-push check could wave through code that was only partly tested.
  Kind: fix.
  Source: review-2026-12-12 RC-27; 02 lane G (local-ci.sh:139).

- ✅ [CL-0183] **Moving a code file under docs/ or renaming it to .md counts as a documentation-only push.**
  Review type: Codebase.
  .githooks/pre-push:79 runs git diff --name-only with rename detection, so
  git mv code.py docs/code.md lists only docs/code.md and local CI is
  skipped. Fix: add --no-renames. Proof test: in a temp repo, renaming a .py
  to docs/x.md is classified as a code change.
  Severity: bug. Batch: BUG-7.
  Resolved (2026-12-22): the hook uses --no-renames. Tests:
  tests/test_ci_scripts.py.
  **Layman:** A code change disguised as a rename could skip the tests before pushing.
  Kind: fix.
  Source: review-2026-12-12 RC-27; 02 lane G (.githooks/pre-push:79).

- ✅ [CL-0184] **Stopping local-ci.sh with TERM also kills the program that started it.**
  Review type: Codebase.
  local-ci.sh:145 runs kill -TERM 0, which reaches the caller's process
  group (pre-push, git push, a wrapper): the probe's caller exited 143. Fix:
  record the leg PIDs and kill their trees, or start legs with setsid and
  signal those groups. Proof test: a caller script survives a TERM sent to
  local-ci.sh.
  Severity: bug. Batch: BUG-7.
  Resolved (2026-12-22): each leg has its own process group, and only
  those are stopped. Tests: tests/test_ci_scripts.py.
  **Layman:** Cancelling the local checks can also cancel whatever started them.
  Kind: fix.
  Source: review-2026-12-12 RC-27; 02 lane G (local-ci.sh:145).

- ✅ [CL-0185] **A birthday test fails every May.**
  Review type: Test.
  tests/test_routes.py:755 test_date_follows_the_date_format_setting: for
  dmy the short and long month names are both 'May', so one assert needs it
  present and another absent. Logic only, not run in May. Fix: skip the %B
  check when %B equals %b, or freeze the date. Proof test: the test with a
  patched May date fails before and passes after.
  Severity: bug. Batch: BUG-7.
  Resolved (2026-12-22): the long-name check is skipped when both names
  are the same. Tests: tests/test_routes.py.
  **Layman:** One test will fail every May for no real reason.
  Kind: audit-fix.
  Source: review-2026-12-12 RT-02.

- ✅ [CL-0186] **Custom-field values and Google addresses lose their line breaks when a contact is edited and saved.**
  Review type: Codebase.
  templates/contact_form.html:112 renders cf_value as a single-line input; a
  Google address (google_sync.py:928-932) loses its breaks on save, becomes
  'Street 1City', and the next sync pushes that. Fix: a textarea rows=1
  (also in the template row), styled like the inputs. Proof test: a custom
  value 'a\nb' round-trips the edit form unchanged.
  Severity: bug. Batch: FE-1.
  Resolved (2026-12-22): the value box is a textarea, and line breaks
  are stored as one character. Tests: tests/test_frontend.py.
  **Layman:** Editing a contact can squash a multi-line address into one line and send that to Google.
  Kind: fix.
  Source: review-2026-12-12 RC-F open question (contact_form.html:112); RC-D (Google addresses).

- ✅ [CL-0187] **Card view and the narrow-screen layout hide Select all, Select group and the sort links.**
  Review type: Codebase.
  static/style.css:1061 and :1152 set thead display:none, which holds
  select-all (contacts.html:101), the Name/Type sort links (:103-105) and
  group-select (_macros.html:88). Fix: keep those controls in a compact bar
  (labels visually hidden), or add them to the card-view toolbar. Proof
  test: card view still renders select-all and sort links; a CSS scrape.
  Severity: bug. Batch: FE-1.
  Resolved (2026-12-22): the heading row stays as a bar holding only the
  controls. Tests: tests/test_app_js.py.
  **Layman:** In card view you cannot select all contacts or change the sort order.
  Kind: fix.
  Source: review-2026-12-12 RC-20 (part); RC-F (style.css:1152).

- ✅ [CL-0188] **Multi-line notes display as one run-on paragraph on the contact page.**
  Review type: Codebase.
  templates/contact_detail.html:60 renders notes in a dd and style.css has
  no white-space rule for it, so line breaks collapse. Fix: a class on that
  dd with white-space: pre-line. Proof test: a note with a newline renders
  the dd with the new class, and a style.css scrape finds the rule.
  Severity: bug. Batch: FE-1.
  Resolved (2026-12-22): custom values too, which had the same fault.
  Tests: tests/test_frontend.py.
  **Layman:** Notes written on several lines show as one long line.
  Kind: fix.
  Source: review-2026-12-12 RC-28 (part); RC-F (contact_detail.html:60).

- ✅ [CL-0189] **The photo placeholder colour uses a style variable that is never defined.**
  Review type: Codebase.
  static/style.css:426 uses var(--surface-2), defined nowhere, so the
  light-grey fallback shows behind photos on dark themes. Fix: use
  var(--surface-hover) or define --surface-2 per theme. Proof test: a
  style.css scrape asserting every var(--x) used is defined.
  Severity: bug. Batch: FE-1.
  Resolved (2026-12-22): uses --surface-hover. Tests:
  tests/test_frontend.py checks every variable used.
  **Layman:** On dark themes, photos sit on a light grey box.
  Kind: fix.
  Source: review-2026-12-12 04/RR-12.

- ✅ [CL-0190] **On the Duplicates page, unticking one copy of a contact leaves its twin ticked, so it is still merged or deleted.**
  Review type: Codebase.
  static/app.js:216-238: a contact in two groups has two boxes; unticking
  one left the other checked and the bar still counted it. Fix: on any
  change, set every .row-select with the same value alike, recompute group
  boxes, keep the count distinct. Proof test: headless-Chrome harness case,
  red before, green after.
  Severity: bug. Batch: FE-2.
  Resolved (2026-12-22): every box of a contact changes together. Tests:
  tests/test_app_js.py.
  **Layman:** Unticking a contact on the Duplicates page may not stop it being merged or deleted.
  Kind: fix.
  Source: review-2026-12-12 RC-19; RC-F (app.js:217).

- ✅ [CL-0191] **On Settings, a bad "Contacts per page" number on a hidden tab makes Save seem to do nothing.**
  Review type: Codebase.
  templates/settings.html:94 and static/app.js:600-641: an invalid number
  input on a hidden tab blocks submit with no visible message. Fix: an
  invalid listener (capture, on the form) that selects the tab holding the
  control and focuses it. Proof test: headless-Chrome harness case, red
  before, green after.
  Severity: bug. Batch: FE-2.
  Resolved (2026-12-22): the tab holding the refused value opens. Tests:
  tests/test_app_js.py.
  **Layman:** Saving settings can silently fail because the problem is on a tab you cannot see.
  Kind: fix.
  Source: review-2026-12-12 RC-20 (part); RC-F (settings.html:94).

- ✅ [CL-0192] **"Recently viewed" keeps contacts that were deleted, merged away or renamed.**
  Review type: Codebase.
  static/app.js:299-345 only adds and trims entries; nothing removes one on
  delete or merge, or refreshes a name, so the list links to a 404. Fix:
  drop the entry when a delete/merge redirect lands and refresh the name on
  the detail page (or a small server id check). Proof test: headless-Chrome
  harness case, red before, green after.
  Severity: bug. Batch: FE-2.
  Resolved (2026-12-22): the list page asks the server for current
  names, which also covers a Google sync. Tests: tests/test_app_js.py,
  tests/test_frontend.py.
  **Layman:** The "Recently viewed" list can show people you deleted, and the link leads nowhere.
  Kind: fix.
  Source: review-2026-12-12 RC-20 (part); RC-F (app.js:316).

- ✅ [CL-0193] **Pressing Escape removes the form error list that should stay on screen.**
  Review type: Codebase.
  static/app.js:153-157 removes every .flash on Escape, including the error
  lists at contact_form.html:23 and settings.html:9, which have no dismiss
  button; app.js:17-19 says they must stay. Fix: remove only .flash elements
  holding .flash-dismiss. Proof test: headless-Chrome harness case, red
  before, green after.
  Severity: bug. Batch: FE-2.
  Resolved (2026-12-22): only messages with a dismiss button go. Tests:
  tests/test_app_js.py.
  **Layman:** Pressing Escape hides the list of things you still need to fix on a form.
  Kind: fix.
  Source: review-2026-12-12 RC-28 (part); RC-F (app.js:156).

- ✅ [CL-0194] **"Move field up/down" drops keyboard focus to the page.**
  Review type: Codebase.
  static/app.js:543-552 moves the row with insertBefore and focus falls to
  BODY. Fix: call target.focus() after insertBefore in both branches. Proof
  test: headless-Chrome harness case, red before, green after.
  Severity: bug. Batch: FE-2.
  Resolved (2026-12-22): focus returns to the button. Tests:
  tests/test_app_js.py.
  **Layman:** Keyboard users lose their place after moving a custom field.
  Kind: fix.
  Source: review-2026-12-12 RC-28 (part); RC-F (app.js:546).

- ✅ [CL-0195] **In the confirm dialog, Tab escapes the focus trap after clicking the message text.**
  Review type: Codebase.
  static/app.js:72-89, 123-131: the Tab trap listens on the modal; clicking
  the message moves focus to BODY and the document branch handles only
  Escape, so Tab reaches controls behind. Fix: handle Tab in the
  document-level modal branch (or tabindex=-1 on the modal). Proof test:
  headless-Chrome harness case, red before, green after.
  Severity: bug. Batch: FE-2.
  Resolved (2026-12-22): Tab is handled wherever focus is. Tests:
  tests/test_app_js.py.
  **Layman:** Keyboard users can slip out of a confirmation box to the page behind it.
  Kind: fix.
  Source: review-2026-12-12 RC-28 (part); RC-F (app.js:79); CL-0073 missed case.

- ✅ [CL-0196] **Clicking a Settings tab does not move keyboard focus to it, as the spec requires.**
  Review type: Codebase.
  static/app.js:630 calls select(tab, false) on click; page-construction
  spec :331 says focus moves to the clicked tab, so in browsers that do not
  focus buttons on click the arrow keys stay dead. Fix: pass true on click.
  Proof test: headless-Chrome harness case, red before, green after.
  Severity: bug. Batch: FE-2.
  Resolved (2026-12-22): a click focuses the tab. Tests:
  tests/test_app_js.py.
  **Layman:** After clicking a Settings tab, the arrow keys may not move between tabs.
  Kind: fix.
  Source: review-2026-12-12 RC-28 (part); RC-F (app.js:630).

- ✅ [CL-0197] **Unverified: a rename may not reach Google, and the next sync may restore the old name.**
  Review type: Codebase.
  google_sync.py:513 sets unstructuredName on names[0] but keeps the old
  givenName/familyName. If Google prefers the structured fields, the rename
  is lost and the echo restores it. Needs a real Google account. Check:
  rename a synced contact, sync twice, compare. Proof test: if confirmed, a
  push test asserting given/family are cleared or set.
  Severity: bug. Batch: considered.
  2026-12-24: a rename now sends only the whole name, so the old parts
  cannot win. Not seen on a real account.
  **Layman:** Renaming a contact may not stick after a Google sync; nobody has checked.
  Kind: audit-fix.
  Source: review-2026-12-12 lane D open question (google_sync.py:513).

- 💭 [CL-0198] **Unverified: Google contacts with only an organisation may never be imported.**
  Review type: Codebase.
  google_sync.py:857-860 skips a person with no names entry, so a
  company-only Google contact may be dropped. Needs a real Google account to
  see what Google sends. Check: create an organisation-only contact on
  Google and sync. Proof test: if confirmed, _upsert_person with an
  organisations-only person creates a company.
  Severity: bug. Batch: considered.
  Since CL-0337 such a contact is brought in under its organization. Not
  seen on a real account.
  **Layman:** Company-only contacts in Google might never arrive in the app; nobody has checked.
  Kind: audit-fix.
  Source: review-2026-12-12 lane D open question (google_sync.py:857-860).

- ✅ [CL-0199] **Add a headless-Chrome test harness so static/app.js fixes can be proven.**
  Review type: Test.
  No JavaScript test runner exists (CL-0073/CL-0084 recorded the gap). The
  frontend verifier proved its JS findings by driving headless Chrome on a
  small HTML page loading static/app.js. Fix: a pytest fixture doing that,
  skipped when Chrome is absent, run in local CI. Proof test: one harness
  test red on a seeded JS bug, green on fixed code.
  Severity: other. Batch: FE-1.
  Resolved (2026-12-22): tests/test_app_js.py drives Chrome on the
  running app; scripts/gate.sh fails without Chrome.
  **Layman:** The web page scripts have no automatic tests; this adds the tool needed to test them.
  Kind: audit-fix.
  Source: review-2026-12-12 RT 1.3 (no JS test runner); D method note.

- ✅ [CL-0200] **Six sync tests would pass even if the "last synced" time were wiped.**
  Review type: Test.
  tests/test_two_way_sync.py:370, 618, 678, 690, 700, 714 assert only !=
  '2020-01-01T00:00:00Z', which a NULL satisfies. Fix: one helper asserting
  the baseline is not None and later than before. Proof test: with Step 3
  mutated to write NULL the new tests fail.
  Severity: other. Batch: TST-1.
  Resolved (2026-12-22): _assert_baseline_advanced refuses NULL at all six
  places. Tests: tests/test_two_way_sync.py.
  **Layman:** Tests meant to prove sync remembers when it last ran would not notice if it forgot.
  Kind: audit-fix.
  Source: review-2026-12-12 RT-08.

- ✅ [CL-0201] **The "sync never deletes on Google" test cannot fail.**
  Review type: Test.
  tests/test_two_way_sync.py:352-365 TestNoDeletions deletes a contact whose
  link row cascades away, so no code has anything to delete. Fix: keep a
  pending row or Google tombstone the sync could wrongly delete, then assert
  deleteContact is never called. Proof test: injecting a deleteContact call
  makes the new test fail.
  Severity: other. Batch: TST-1.
  Resolved (2026-12-22): the sync now meets a contact deleted here with
  its push echo, and a tombstone for a pending edit.
  Tests: tests/test_two_way_sync.py.
  **Layman:** A test meant to prove sync never deletes from Google would pass even if it did.
  Kind: audit-fix.
  Source: review-2026-12-12 RT-09.

- ✅ [CL-0202] **No test drives the Disconnect button's route.**
  Review type: Test.
  routes/sync.py:136-140: no test posts to /sync/disconnect;
  revoke_credentials is tested only directly. Fix: a route test: without a
  CSRF token 403 and the token kept; with one (urlopen patched) redirect to
  /sync, flash "Disconnected from Google.", token removed. Proof test: the
  new test fails if the route stops revoking or drops the CSRF check.
  Severity: other. Batch: TST-1.
  Resolved (2026-12-22): TestDisconnectRoute, with and without a CSRF
  token. Tests: tests/test_hardening.py.
  **Layman:** The Disconnect-from-Google button has no automatic test.
  Kind: audit-fix.
  Source: review-2026-12-12 01 §1.3 (sync disconnect route).

- ✅ [CL-0203] **The "update sets edited time" test cannot fail.**
  Review type: Test.
  tests/test_models.py:622: with update_contact not calling _mark_edited the
  test still passes, since create already set the value. Fix: back-date
  edited_at by SQL after create and assert update moves it. Proof test: red
  under that mutation.
  Severity: other. Batch: TST-1.
  Resolved (2026-12-22): the edited time is back-dated before the update.
  Tests: tests/test_models.py.
  **Layman:** A test meant to prove edits are time-stamped would not notice if they were not.
  Kind: audit-fix.
  Source: review-2026-12-12 RT-10.

- ✅ [CL-0204] **The sort-by-type test would pass if sorting were ignored.**
  Review type: Test.
  tests/test_routes.py:266 uses Acme (company) and Alice (individual), so
  name, type and insert order agree. Fix: make the orders differ (company
  Zed, individual Alice). Proof test: red when sort=type is ignored.
  Severity: other. Batch: TST-1.
  Resolved (2026-12-22): only the type order gives the expected rows.
  Tests: tests/test_routes.py.
  **Layman:** A sorting test passes by coincidence.
  Kind: audit-fix.
  Source: review-2026-12-12 RT-12.

- ✅ [CL-0205] **Tag-link tests accept any matching text on the page.**
  Review type: Test.
  tests/test_tags.py:197, 284, 292 check b'tag=keep' in data or count >= 1;
  test_union_default passes tags already unioned. Fix: parse the sort-header
  and Next hrefs as test_back_navigation does; call merge_contacts without
  tags for the default. Proof test: red when the tag is dropped from those
  links or the union removed.
  Severity: other. Batch: TST-1.
  Resolved (2026-12-22): the header and Next links are parsed. The tag
  union is tested through the merge page, which makes it (tags spec
  INV-8); merge_contacts has no default union. Tests: tests/test_tags.py.
  **Layman:** Some tag tests would pass even if the feature broke.
  Kind: audit-fix.
  Source: review-2026-12-12 RT-11.

- ✅ [CL-0206] **Assorted test assertions are too loose to fail.**
  Review type: Test.
  test_routes.py:147, 530, 780; test_import_routes.py:210 (an or that is
  nearly always true); test_frontend.py:45; test_back_navigation.py:123;
  test_server_control.py:103; test_port.py:134, 145; test_browser.py:27;
  test_models.py:919; test_importer.py:90-96. Fix: tighten each to the value
  its name claims. Proof test: each red under a targeted mutation.
  Severity: other. Batch: TST-1.
  Resolved (2026-12-22): each listed test now checks the value its name
  claims, and was seen failing on a deliberate break.
  **Layman:** Several tests check too little to catch a real fault.
  Kind: audit-fix.
  Source: review-2026-12-12 RT-13, RT-14, RT-15.

- ✅ [CL-0207] **The real restart and shutdown code, and most launcher, tray and browser failure paths, are never run by a test.**
  Review type: Test.
  server_control.py:79-112 returns early under PYTEST_CURRENT_TEST, so
  sleep, spawn and os._exit never run. Also untested: browser.open_url
  OSError fallback, launcher signal handlers, crash under LWSM_MANAGED,
  frozen --google-auth, tray.run_tray. Fix: inject sleep/Popen/os._exit
  fakes, delenv the guard. Proof test: each red against a mutated body.
  Severity: other. Batch: TST-2.
  Resolved (2026-12-22): sleep, Popen and _exit are recorders and the
  real body runs; real signals, a crash without a tray, frozen
  --google-auth, the xdg-open fallback and run_tray are covered.
  Tests: tests/test_server_control.py, tests/test_browser.py,
  tests/test_tray.py, tests/test_tray_stops_with_server.py,
  tests/test_packaging.py.
  **Layman:** The code that restarts or stops the app, and its failure handling, is never actually tested.
  Kind: audit-fix.
  Source: review-2026-12-12 RT-07; 01 §1.3 (launcher, tray, browser paths).

- ✅ [CL-0208] **Several smaller code paths have no test.**
  Review type: Test.
  Untested: models.py:1266 merge 'not found'; LIKE escape beyond '%'
  (test_models.py:416); server_control._is_within; tray._load_icon_image;
  launcher._install_file_logging; secret-key mode 0600. To confirm:
  multi-card vCard, bad upload extension, non-UTF-8 CSV. Fix: one small test
  each. Proof test: each red on a mutated path.
  Severity: other. Batch: TST-2.
  Resolved (2026-12-22): one test per listed path, including the three to
  confirm. Tests: tests/test_import.py, tests/test_models.py,
  tests/test_server_control.py, tests/test_tray.py,
  tests/test_packaging.py, tests/test_config.py, tests/test_vcard.py,
  tests/test_import_routes.py.
  **Layman:** Some smaller parts of the app have no automatic tests.
  Kind: audit-fix.
  Source: review-2026-12-12 01 §1.3 (remaining paths).

- ✅ [CL-0209] **Remove or rewrite tests that are no longer needed.**
  Review type: Test.
  tests/test_models.py:317 test_count (its helper is gone) and :340;
  tests/test_packaging.py:102 and tests/test_port.py:173 (superseded by
  test_launcher_no_autoopen); tests/test_packaging.py:127 greps for a word a
  comment would satisfy. Fix: delete, or parse real requirement lines. Proof
  test: refactor; the covering tests still pass.
  Severity: other. Batch: TST-2.
  Resolved (2026-12-22): four repeats removed; the pystray test reads real
  requirement lines.
  **Layman:** A few tests are leftovers that check nothing new.
  Kind: refactor.
  Source: review-2026-12-12 RT 1.1.

- ✅ [CL-0210] **Merge repeated tests and shared fixtures.**
  Review type: Test.
  Repeats: test_models.py:526-535, 681-685, 759-764; test_photos.py:91, 173,
  280; test_import_routes.py:79, 90; test_two_way_sync.py:188, 204;
  test_port.py:53-63; test_tray.py with TestTrayStopper; app/db fixtures and
  fake-server stubs copied across files. Fix: parametrize; move shared
  fixtures to conftest. Proof test: refactor; suite green.
  Severity: other. Batch: TST-2.
  Resolved (2026-12-22): app, db, client and the fake launcher start are
  fixtures in tests/conftest.py. The test_photos.py repeats were already
  gone.
  **Layman:** Several tests repeat each other and could be combined.
  Kind: refactor.
  Source: review-2026-12-12 RT 1.5.

- ✅ [CL-0211] **Split tests that check several behaviours, and move misplaced ones.**
  Review type: Test.
  test_models.py:133, 194, 904; test_tags.py:234; test_routes.py:395 (merge
  half asserts only 200); test_hardening.py:451; test_two_way_sync.py:188,
  230, 838, 977; test_server_control.py:128, 146-248. Fix: one behaviour per
  test; move launcher classes and route tests to their own modules. Proof
  test: refactor; suite green.
  Severity: other. Batch: TST-2.
  Resolved (2026-12-22): each listed test split. The restart-wait tests
  moved to tests/test_launcher.py; TestRespawnCommand stayed, since the
  code it tests is in server_control.py.
  **Layman:** Some tests check several things at once, so a failure is hard to read.
  Kind: refactor.
  Source: review-2026-12-12 RT 1.6.

- ✅ [CL-0212] **Adding a setting needs three hand-kept lists that no test keeps in step.**
  Review type: Debt.
  settings.py:94-105 SETTINGS_VALIDATORS, SETTINGS_DEFAULTS and _ALLOWED
  must agree; a key missing from the validators makes save fail "Unknown
  setting"; tests/test_settings.py:150 checks only offered choices. Fix: a
  test asserting the key sets are equal. Proof test: it fails if a key is
  missing from either.
  Severity: other. Batch: TST-2.
  Resolved (2026-12-22): the defaults and validators must hold the same keys,
  a choice set must belong to a real setting, and each default must pass its
  own validator. _ALLOWED holds only the fixed-choice settings, so it is not
  held equal. Tests: tests/test_settings.py.
  **Layman:** Adding a new setting is easy to get half right.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-33.

- ✅ [CL-0213] **A missing release download still publishes the release as a success.**
  Review type: Debt.
  .github/workflows/release.yml:62-65, 81-84, 98-102 upload without
  if-no-files-found, and the release step (:143-150) lacks
  fail_on_unmatched_files, so a missing file only warns. Fix:
  if-no-files-found: error on all three; fail_on_unmatched_files: true.
  Proof test: none (workflow YAML); actionlint stays clean.
  Severity: other. Batch: DEP-1.
  Shipped 2026-12-22 in 30fda62.
  **Layman:** A release could go out missing one of its downloads without anyone being told.
  Kind: fix.
  Source: review-2026-12-12 RC-10; 02 lane G (release.yml:147).

- ✅ [CL-0214] **Windows and macOS release builds use Python 3.12 with no recorded reason.**
  Review type: Debt.
  release.yml:76, :95 use 3.12 while CI tests 3.12-3.14 and the DESIGN §3
  register says nothing is held. Fix: build on the newest matrix Python, or
  add a §3 register row with the reason and a re-test trigger. Proof test:
  none (workflow); a workflow_dispatch dry run builds both.
  Severity: other. Batch: DEP-1.
  2026-12-22: both moved to 3.15 in 4d8cc19. Windows needed python3t.dll
  added to the bundle (c7ecb08); the .exe from rehearsal run 51049714966
  answers 200 on /sync on the Windows test PC. Left: a macOS build on 3.15.
  GitHub had no macOS runner free that day and cancelled the job unstarted.
  Re-run with: gh run rerun 51049714966 --failed. Close this once build-macos
  is green, before any release.
  Resolved (2026-12-22). Attempt 2 of run 51049714966 was green on every
  build, macOS on Python 3.15 included.
  **Layman:** The Windows and Mac downloads are built with an older Python than the rules allow, with no reason written down.
  Kind: audit-fix.
  Source: review-2026-12-12 RC-10; DEP Python in release builds; DESIGN §3 (F166 part).

- ✅ [CL-0215] **The newest stable Python, 3.15, is not in the test matrix.**
  Review type: Debt.
  .github/workflows/ci.yml:35 and local-ci.sh:47 CI_PYTHONS stop at 3.14;
  the suite passes on 3.15.1 (605). Fix: add 3.15 to both together and run
  ./local-ci.sh. Proof test: none; local-ci.sh's matrix guard fails if only
  one side changes.
  Severity: other. Batch: DEP-1.
  Shipped 2026-12-22 in 762e8eb and c7a37d3; green on 3.15 locally and
  on GitHub.
  **Layman:** The newest Python is not tested, against the project rule to track latest.
  Kind: audit-fix.
  Source: review-2026-12-12 DEP Python CI matrix.

- ✅ [CL-0216] **ruff is held at 0.16 although 0.17.7 passes cleanly.**
  Review type: Debt.
  requirements-dev.txt:5 ruff~=0.16.1 (a correct 0.x cap under DESIGN §3,
  but behind latest); ruff check passes on 0.17.7. Fix: ruff~=0.17.7, so the
  §3 register can stay empty. Proof test: scripts/gate.sh python, ruff step
  green.
  Severity: other. Batch: DEP-1.
  Shipped 2026-12-22 in efdba3b, at 0.17.8, the latest by then.
  **Layman:** A code-checking tool is one version behind for no reason.
  Kind: audit-fix.
  Source: review-2026-12-12 DEP ruff; DESIGN §3 (F166 part).

- ✅ [CL-0217] **The SHA-pinned release action is two patches behind.**
  Review type: Debt.
  .github/workflows/release.yml:143 pins softprops/action-gh-release v3.0.3;
  latest is v3.0.5. Fix: resolve v3.0.5's annotated tag to its commit SHA
  and update the pin and its comment. Proof test: none; a workflow_dispatch
  dry run.
  Severity: other. Batch: DEP-1.
  Shipped 2026-12-22 in 3bdb30c, at v3.1.0, the latest by then. A
  rehearsal run skips the publish step, so the next release is its first
  real use.
  **Layman:** The tool that publishes releases is slightly out of date.
  Kind: audit-fix.
  Source: review-2026-12-12 DEP softprops/action-gh-release.

- ✅ [CL-0218] **On main, a queued CI run is still cancelled when a newer push arrives.**
  Review type: Debt.
  .github/workflows/ci.yml:20-25: GitHub replaces a queued run in the same
  concurrency group even with cancel-in-progress false (documented rule, not
  run live); the comment says main is never cancelled. Fix: add
  github.run_id to the group key for main and tags. Proof test: none
  (workflow YAML).
  Severity: other. Batch: DEP-1.
  Shipped 2026-12-22 in 061a014.
  **Layman:** Some test runs on the main branch can be skipped without notice.
  Kind: fix.
  Source: review-2026-12-12 RC-27; 02 lane G (ci.yml:25).

- ✅ [CL-0219] **The 100-column line limit is claimed but not enforced.**
  Review type: Debt.
  pyproject.toml selects only E4, E7, E9, so the line-length 100 is never
  checked; about 12 lines exceed it (photos.py:191, routes/contacts.py:332,
  google_sync.py:795, launcher.py:124, :146, tests). CLAUDE.md says ruff
  enforces it. Fix: wrap them and add E501 to select. Proof test: ruff check
  --select E501 clean.
  Severity: other. Batch: DEP-1.
  Shipped 2026-12-22 in 524accf.
  **Layman:** A tidiness rule the project says is checked is not actually checked.
  Kind: audit-fix.
  Source: review-2026-12-12 CC ruff E501 (A, B, C, E); 04.

- ✅ [CL-0220] **Import is slow on big files: one commit per row.**
  Review type: Codebase.
  models.py:1134 and routes/import_export.py:144 commit each row: 2000 rows
  took 4.54 s, so a 1 MiB CSV of ~15k rows would take ~35 s. Split between
  commit and phone parsing unmeasured. Fix: profile; if commits dominate,
  one transaction with a savepoint per row. Proof test: perf, time 2000 rows
  before and after; import tests cover behaviour.
  Severity: other. Batch: PERF-1.
  2026-12-22: shipped in 687d0a3. Commits took nearly all the time. Rows are
  saved 500 per transaction, not one per file, so another save never waits
  long. 2000 rows: about 6 s before, about 0.5 s after.
  **Layman:** Importing a large file takes much longer than it needs to.
  Kind: perf.
  Source: review-2026-12-12 RC-32 (models.py:1134); lane P1.

- ✅ [CL-0221] **Sync talks to Google one contact at a time.**
  Review type: Codebase.
  google_sync.py:652-674 creates, :579/:679-682 gets and updates, :363-369
  downloads photos one by one; DESIGN §7 targets 1000 contacts in under 10
  s. Unmeasured. Fix: measure with a counting fake; then People API batch
  create/update, keeping per-contact errors. Proof test: a 200-contact first
  sync makes at most ceil(200/batch) create calls.
  Severity: other. Batch: PERF-1.
  Resolved (2026-12-22): measured with a counting fake, 200 new contacts
  took 200 create calls and 200 edits took 200 reads plus 200 updates;
  each is now one call per 200 contacts. A refused batch is sent again
  without the contact Google names. Not run against a real Google
  account. Photos moved to CL-0315, a lost reply to CL-0314. Spec:
  docs/specs/2026-07-02-two-way-google-sync.md section 5.
  Run against a real Google account on 2026-12-23: the batched read and update
  worked for two contacts. The batched create has not run there yet.
  Seen 2026-12-23: the batched create added one contact to a real Google
  account.
  **Layman:** A first sync with many contacts may be slow.
  Kind: perf.
  Source: review-2026-12-12 RC-29; lane P1.

- ✅ [CL-0222] **run.sh runs pip several times on every launch.**
  Review type: Codebase.
  run.sh:43-57 runs pip list, pip install --dry-run and small
  per-requirement checks, about 1.2 s on every launch, even one that only
  opens the browser. Fix: skip the sync when requirements.txt and the
  interpreter are unchanged since the last good sync (stamp file). Proof
  test: a second run with an unchanged stamp calls no pip.
  Severity: other. Batch: PERF-1.
  Resolved (2026-12-22): run.sh checks for updates on the first launch
  of each day and after requirements.txt or the venv changes, not on
  every launch: 2.2 s before, 0.05 s after. Not keyed on
  requirements.txt alone, which would have stopped the security updates
  of CL-0136.
  **Layman:** Starting from source waits about a second on package checks every time.
  Kind: perf.
  Source: review-2026-12-12 RC-31; perf P1 (run.sh:54).

- ✅ [CL-0223] **Card view forces a page reflow for every card.**
  Review type: Codebase.
  static/app.js:395-404 reads each card's height then writes its position in
  one loop: 200 cards took 162-208 ms; reading all first then writing took
  73 ms. Fix: read heights into an array, then write; same for the
  Duplicates tbodies. Proof test: refactor; harness asserts card positions
  unchanged.
  Severity: other. Batch: PERF-1.
  Resolved (2026-12-22): sizes are read for every card and group before
  any is placed.
  **Layman:** Card view lays out more slowly than it needs to.
  Kind: perf.
  Source: review-2026-12-12 RC-30; RC-F/P2 (app.js:399).

- ✅ [CL-0224] **Each list row carries its own hidden favourite form, 14% of the page.**
  Review type: Codebase.
  templates/contacts.html:150-158 and _macros.html:57: at 200 rows the fav
  forms are 65,784 of 467,783 bytes. Fix: make the star a button with
  name/value and formaction on #bulk-form (already carries CSRF and ref).
  Proof test: favourite toggle tests stay green; a new test finds no
  fav-<id> forms in the list.
  Severity: other. Batch: PERF-1.
  Resolved (2026-12-23): the star is a submit button of #bulk-form, with
  formaction and the wanted state as its value. The new list test failed
  before the change and passes after it.
  **Layman:** The contacts page is bigger than it needs to be.
  Kind: optimize.
  Source: review-2026-12-12 RC-32 (part); RC-P2 (contacts.html:153).

- ✅ [CL-0225] **An unknown ?sort= value sorts by name but marks no column.**
  Review type: Debt.
  routes/contacts.py:203-204 falls back to name order but passes the raw
  value to the template, so no header shows aria-sort or an arrow. Fix:
  normalise sort to a known key before rendering. Proof test: GET
  /contacts?sort=bogus marks the Name column.
  Severity: other. Batch: RD-1.
  Resolved (2026-12-23): the route settles sort and direction before the page
  is drawn. An unknown direction had the same fault: it sorted ascending and
  showed descending. Two test cases failed before the fix and pass after it.
  **Layman:** A strange link can show a sorted list with no sign of how it is sorted.
  Kind: review-fix.
  Source: review-2026-12-12 04/RR-25.

- ✅ [CL-0226] **The field-length check is written twice, in the model and the form.**
  Review type: Debt.
  models.py:926-933 and routes/contacts.py:138-145 repeat the length rule.
  Fix: one helper used by both. Do it after the BUG-3 note/merge fixes.
  Proof test: refactor; existing validation tests.
  Severity: other. Batch: RD-1.
  **Layman:** The same rule lives in two places and could drift apart.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-01.

- ✅ [CL-0227] **create_app imports models locally for no reason.**
  Review type: Debt.
  app.py:59 imports backfill_lookup inside create_app, but app.py:19 already
  imports from models. Fix: import it at the top. Proof test: refactor;
  start-up tests.
  Severity: other. Batch: RD-1.
  **Layman:** A small oddity that makes a reader wonder if something breaks.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-23.

- ✅ [CL-0228] **The phone-region lookup is written twice.**
  Review type: Debt.
  settings.py:136-139 repeats models.py:107-110 (query and default);
  _stored_region's docstring says it exists to stop such drift. Fix: one
  reader in settings.py that models calls. Proof test: refactor; settings
  and region tests.
  Severity: other. Batch: RD-1.
  **Layman:** The same lookup lives in two places.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-26.

- ✅ [CL-0229] **The letter filter builds identical SQL in both branches.**
  Review type: Debt.
  models.py:223-232: the # and A-Z branches append the same condition and
  differ only in the bound value. Fix: compute the value, append once. Proof
  test: refactor; letter-filter tests.
  Severity: other. Batch: RD-1.
  **Layman:** Code is longer than it needs to be.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-27.

- ✅ [CL-0230] **The company-or-person rule is written twice, in the vCard and Google importers.**
  Review type: Debt.
  vcard.py:178-179 and google_sync.py:874-876 both say an organisation
  without a personal name is a company (vCard adds KIND). Fix: one helper,
  e.g. models.classify_contact_type(org, has_personal_name, kind=None); do
  it after the BUG-5 company fix. Proof test: refactor; TestCompanyDetection
  and test_vcard.py.
  Severity: other. Batch: RD-1.
  **Layman:** The same rule lives in two places.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-37 (A, B).

- ✅ [CL-0231] **vcard.emit() is used only by tests.**
  Review type: Debt.
  vcard.py:87-90: grep finds emit( only in tests/test_vcard.py; the route
  uses iter_emit. Fix: move it into the test file (update
  tests/test_vcard.py in the same commit), or document it as a test helper.
  Proof test: refactor; tests/test_vcard.py passes.
  Severity: other. Batch: RD-1.
  **Layman:** Production code carries a function only the tests use.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-43; E cross-reference.

- ✅ [CL-0232] **delete_photo repeats what _remove_quietly does.**
  Review type: Debt.
  photos.py:252-256 hand-rolls the try/except FileNotFoundError that
  _remove_quietly (:131) already holds. Fix: call _remove_quietly for both
  paths. Proof test: refactor; tests/test_photos.py.
  Severity: other. Batch: RD-1.
  **Layman:** Repeated code.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-44.

- ✅ [CL-0233] **Photo temp-file names use the raw contact id without the int() guard.**
  Review type: Debt.
  photos.py:185, :213 build the _atomic_write prefix from contact_id
  directly, while the path helpers (:114-116) force int(); safe only because
  callers pass ints. Fix: int(contact_id) in both prefixes. Proof test:
  refactor; photo tests.
  Severity: other. Batch: RD-1.
  **Layman:** A safety check is applied in one place but not its neighbour.
  Kind: review-fix.
  Source: review-2026-12-12 04/RR-45.

- ✅ [CL-0234] **vCard _param_value silently fails for a lower-case key.**
  Review type: Debt.
  vcard.py:223 compares p.upper() with key + '=', so a lower-case key
  returns None; all callers pass upper case today. Fix: upper-case key
  inside the function. Proof test: _param_value(['charset=x'], 'charset') ==
  'x'.
  Severity: other. Batch: RD-1.
  **Layman:** A hidden trap for whoever calls this next.
  Kind: review-fix.
  Source: review-2026-12-12 04/RR-42.

- ✅ [CL-0235] **INV-n labels in models.py and vcard.py do not say which spec they mean.**
  Review type: Debt.
  models.py:604, 810, 963, 1014, 1120, 1252, 1280 and vcard.py:248 cite INV
  numbers that exist in several specs. Fix: name the spec at each use, or
  once per module with a map. Proof test: none (comments).
  Severity: other. Batch: RD-2.
  **Layman:** Code comments point to rules without saying where the rules are written.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-09.

- ✅ [CL-0236] **The migration 004 comment says the mapping is a dict; it is a list.**
  Review type: Debt.
  migrations/004_import_profiles.sql:7 says JSON {source_header: target};
  save_import_profile stores a list (CL-0097). schema_version records
  filenames only, so the edit is safe. Fix: 'list of targets in header order
  (older rows: dict)'. Proof test: none (comment).
  Severity: other. Batch: RD-2.
  **Layman:** A comment describes the old data format.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-28.

- ✅ [CL-0237] **models.py comments: favourites-first sort unexplained, and one sentence written twice.**
  Review type: Debt.
  models.py:290 sorts favourites first with no comment naming the rule (it
  lives only in the favourites spec); models.py:618-621 repeats the same
  sentence about _BIRTHDAY_RE. Fix: one-line comment naming the rule and
  spec; keep one copy of the sentence. Proof test: none (comments).
  Severity: other. Batch: RD-2.
  **Layman:** A reader may undo an intended sort order, and a comment repeats itself.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-29, 04/RR-30.

- ✅ [CL-0238] **config.py comments describe past behaviour.**
  Review type: Debt.
  config.py:68-71 and :182-185 say "the previous behaviour", "unchanged
  behaviour", "previously it was an unhandled ValueError". Fix: state the
  current rule only. Proof test: none (comments).
  Severity: other. Batch: RD-2.
  **Layman:** Comments talk about history instead of what the code does now.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-31.

- ✅ [CL-0239] **vcard.py docstrings: _split_structured understates its use and _escape is mostly history.**
  Review type: Debt.
  vcard.py:67 says _split_structured is only for N, but ADR (:188) uses it
  too; vcard.py:33-39 tells a nine-line story that hides the rule 'fold CR
  to LF before escaping newlines'. Fix: 'structured values (N, ADR)'; state
  the order rule in one sentence. Proof test: none (comments).
  Severity: other. Batch: RD-2.
  **Layman:** Two comments in the contact-file code are misleading or buried in history.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-40, 04/RR-41.

- ✅ [CL-0240] **The resources.py docstring lists the wrong resources.**
  Review type: Debt.
  resources.py:11 omits packaging/icon.png, which tray.py:33 loads through
  resource_path. Fix: drop the list or add packaging/. Proof test: none
  (comment).
  Severity: other. Batch: RD-2.
  **Layman:** A comment is out of date.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-53 (A, C).

- ✅ [CL-0241] **google_sync.py docstrings: is_authenticated hides its network call, SyncResult's is history.**
  Review type: Debt.
  google_sync.py:103 is_authenticated has no docstring yet refreshes over
  the network, rewrites token.json and returns True on an outage; :31-32
  SyncResult says it 'replaces the old (count, error) tuple'. Fix: document
  the refresh, rewrite and outage rule (name kept, specs cite it); 'Outcome
  of one two-way sync; read by attribute.' Proof test: none (comments).
  Severity: other. Batch: RD-3.
  **Layman:** Two comments in the sync code hide what it really does.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-10, 04/RR-39.

- ✅ [CL-0242] **The "missing write permission" handling in sync is written twice.**
  Review type: Debt.
  google_sync.py:668-672 and :721-725 are the same four lines; only the
  leave_pending rows differ, with no comment why. Fix: one helper
  _stop_on_scope_denied(result, rows). Proof test: refactor; scope-denied
  tests in test_two_way_sync.py.
  Severity: other. Batch: RD-3.
  Resolved (2026-12-22): the CL-0221 rewrite left one copy, in
  _push_local_changes.
  **Layman:** Repeated code that could drift apart.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-34.

- ✅ [CL-0243] **The pull's two error branches repeat the same lines.**
  Review type: Debt.
  google_sync.py:324-327 and :329-332 hold the same four lines. Fix: one
  except Exception with the expired-token check first. Proof test: refactor;
  TestMidPaginationPreservesPages.
  Severity: other. Batch: RD-3.
  **Layman:** Repeated code.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-35.

- ✅ [CL-0244] **_upsert_person reuses variable names for different things.**
  Review type: Debt.
  google_sync.py:866 and :925 use value for a phone and then a birthday;
  :869 and :935 compute org_name twice. Fix: reuse org_name from :869;
  rename the phone variable raw_phone. Proof test: refactor; pull tests.
  Severity: other. Batch: RD-3.
  **Layman:** Confusing names in the sync code.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-36.

- ✅ [CL-0245] **The three Google-mapped field names are listed by hand in several places.**
  Review type: Debt.
  google_sync.py:895 (SQL IN list), :531-548, :916-937 and vcard.py:24
  _STANDARD_FIELDS repeat birthday, address, organization. Fix: one
  constant, e.g. models.GOOGLE_MAPPED_FIELDS, used by the SQL placeholders
  and vcard. Proof test: refactor;
  TestPullReplacesDifferentlyCasedLocalFields.
  Severity: other. Batch: RD-3.
  **Layman:** The same list lives in several places.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-38 (part not closed by CL-0114).

- ✅ [CL-0246] **launcher.main is one 138-line function that writes the exit-code rule three times.**
  Review type: Debt.
  launcher.py:92-229; three copies (:202, :223, :229) of
  server_thread.join(); return 1 if crashed.is_set() else 0. Fix: a
  _wait_and_exit_code helper; pull port hand-off and signal setup into small
  functions; main() stays the tested entry. Do after BUG-6. Proof test:
  refactor; launcher test files.
  Severity: other. Batch: RD-4a.
  **Layman:** The start-up code is one long function that is hard to change safely.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-06, 04/RR-49.

- ✅ [CL-0247] **launcher.py comments are wrong or bury their rule.**
  Review type: Debt.
  launcher.py:6 item 2 holds only when PORT is unset; :178-180 says Ctrl-C
  calls shutdown(), but pystray resets SIGINT (pystray/_util/gtk.py:90), so
  on the tray path it does not; :123-134 hides the rule in a story. Fix:
  correct each; say the handlers cover the headless path and SIGTERM. Proof
  test: none (comments).
  Severity: other. Batch: RD-4a.
  **Layman:** Comments in the start-up code say the wrong thing.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-03, 04/RR-07, 04/RR-08; 02 lane E.

- ✅ [CL-0248] **tray.py: a wrong delay comment, and a call into another class's private _attach.**
  Review type: Debt.
  tray.py:41 says there is no delay, but the 0.4 s flush
  (server_control.py:99) still runs; tray.py:83 calls another class's
  _attach. Fix: correct the comment; make _attach public. Proof test:
  refactor; test_tray.py and test_tray_stops_with_server.py.
  Severity: other. Batch: RD-4a.
  **Layman:** A tray comment is wrong and one piece reaches into another's internals.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-50, 04/RR-59.

- ✅ [CL-0249] **The model-edit hook comment says it fires only on model files.**
  Review type: Debt.
  .claude/hook-on-model-edit.sh:5-6 says models only, but :28 also fires on
  db.py. Fix: name db.py in the comment. Proof test: none (comment).
  Severity: other. Batch: RD-4a.
  **Layman:** A helper script comment is out of date.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-52.

- ✅ [CL-0250] **Two copies of the "download and check the checksum" step have drifted apart.**
  Review type: Debt.
  packaging/wine-setup.sh:23-33 and build-linux.sh:52-60 fetch_verify differ
  (-m 300/exit vs -m 120/return). Same sitting: comments at wine-setup.sh:8
  (version copied beside PYVER) and build-linux.sh:14 (bare hash). Fix: one
  sourced packaging/fetch-verify.sh; fix both comments. Proof test:
  refactor; packaging tests.
  Severity: other. Batch: RD-4b.
  **Layman:** Two copies of a download step have drifted apart.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-02, 04/RR-54, 04/RR-55.

- ✅ [CL-0251] **The PyInstaller spec hides its rule in a dated story and excludes pytest without saying why.**
  Review type: Debt.
  packaging/contact-list.spec:50-78 is a 28-line incident comment hiding the
  rule; :106 excludes=['pytest'] has no reason. Fix: state the rule first,
  move the story to the roadmap item; one-line why for the exclude. Proof
  test: none (comments).
  Severity: other. Batch: RD-4b.
  **Layman:** A build file hides why it does what it does.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-57, 04/RR-58.

- ✅ [CL-0252] **The list of GI namespaces is kept by hand in three build files.**
  Review type: Debt.
  packaging/build-linux.sh:20, packaging/contact-list.spec:30-40 and
  release.yml:47-52 each list them; only the spec points back. Fix: make
  each copy point at the others (or source one list). Proof test: refactor;
  packaging tests.
  Severity: other. Batch: RD-4b.
  **Layman:** The same list lives in three build files.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-51.

- ✅ [CL-0253] **release.yml cites "spec §6.1" without naming the spec.**
  Review type: Debt.
  .github/workflows/release.yml:57 comment says spec §6.1 with no file. Fix:
  name the spec file. Proof test: none (comment).
  Severity: other. Batch: RD-4b.
  **Layman:** A comment points to a rule without saying where it is.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-56.

- ✅ [CL-0254] **run.sh name normalisation looks like a typo and has no comment.**
  Review type: Debt.
  run.sh:45, :48 use tr 'A-Z_.' 'a-z--', which is PEP 503 name
  normalisation. Fix: one-line comment saying so. Proof test: none
  (comment).
  Severity: other. Batch: RD-4b.
  **Layman:** A line in the start script looks like a mistake but is correct.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-61.

- ✅ [CL-0255] **local-ci.sh hides two special cases.**
  Review type: Debt.
  local-ci.sh:98 failures=0 resets only a child's copy; :55 breaks without a
  message if the matrix stops being a one-line list. Fix: comment the first;
  make the second fail with a clear message. Proof test: none for the
  comment; the guard message shows on a two-line list.
  Severity: other. Batch: RD-4b.
  **Layman:** The local check script has two traps for whoever edits it.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-62, 04/RR-63.

- ✅ [CL-0256] **find-python.sh needs callers to cd first and does not say so.**
  Review type: Debt.
  packaging/find-python.sh:8 uses a relative path. Fix: resolve it from the
  script's own folder, or state the rule. Proof test: refactor; packaging
  tests.
  Severity: other. Batch: RD-4b.
  **Layman:** A build helper only works from one folder, silently.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-64.

- ✅ [CL-0257] **pre-push: a sentinel string in a file list, and a docs-only list with no pointer to ci.yml.**
  Review type: Debt.
  .githooks/pre-push:85 stores a sentinel in a file-list variable; :93's
  docs-only list must match ci.yml paths-ignore but says nothing. Fix: a
  separate flag variable; a comment naming ci.yml (and one back). Proof
  test: refactor; hook tests from BUG-7.
  Severity: other. Batch: RD-4b.
  **Layman:** The pre-push check has two traps for whoever edits it.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-65; 04/RR-60 (pre-push part).

- ✅ [CL-0258] **Header CSS: a rule that does nothing, blur behind opaque backgrounds, and the dark-theme list kept in three places.**
  Review type: Debt.
  static/style.css:195-198 repeat :183; backdrop-filter (:189) shows only on
  the auto-dark background (:193); badge, scrollbar and header each list the
  dark themes by hand (:35-76, :528-534, :1095-1116). Fix: delete the no-op;
  move the blur to the auto-dark rule; one shared selector list. Proof test:
  refactor; style scrapes.
  Severity: other. Batch: RD-5.
  **Layman:** The page styles have leftover and repeated rules.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-04; RC-32 (style.css:189).

- ✅ [CL-0259] **Mobile and card-view table rules are two copies that can drift.**
  Review type: Debt.
  static/style.css:1059-1080 and :1150-1210 repeat the td::before label,
  .td-check/.td-icon and stacked-row rules. Not covered by CL-0106. Fix: one
  shared selector list. Do after CL-0106 (FE-1). Proof test: refactor; style
  scrapes and the headless card-view check.
  Severity: other. Batch: RD-5.
  **Layman:** Two copies of the same layout rules could drift apart.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-05.

- ✅ [CL-0260] **A .card-title style rule is dead, but two documents name it.**
  Review type: Debt.
  static/style.css:545-555: nothing uses .card-title; page-construction spec
  :158 and DESIGN.md:669 name it. Fix: delete the rule and both mentions in
  one commit. Proof test: refactor; style scrapes and check-doc-facts.
  Severity: other. Batch: RD-5.
  **Layman:** An unused style rule is still described in the documents.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-11.

- ✅ [CL-0261] **History comments in style.css describe rules that are gone.**
  Review type: Debt.
  static/style.css:1212-1219 and :1230-1232 talk about rules 'that used to
  live here'. Fix: cut to what is true now. Proof test: none (comments).
  Severity: other. Batch: RD-5.
  **Layman:** Comments describe code that no longer exists.
  Kind: doc-fix.
  Source: review-2026-12-12 04/RR-13.

- ✅ [CL-0262] **Card-view numbers in app.js must match the CSS by hand.**
  Review type: Debt.
  static/app.js:359-360 CARD_GAP = 14 and CARD_MIN = 240 copy
  style.css:1170-1171 with no pointer back. Fix: read them from CSS custom
  properties, or add a comment in style.css naming app.js. Proof test:
  refactor; harness card layout unchanged.
  Severity: other. Batch: RD-5.
  **Layman:** Two numbers must be kept in step by hand.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-21.

- ✅ [CL-0263] **Name and Type header cells are two hand copies of the sort-link logic.**
  Review type: Debt.
  templates/contacts.html:102-105 repeat next_dir, aria-sort and the arrow.
  Fix: one sort_th(label, key) macro. Proof test: refactor; list sort tests.
  Severity: other. Batch: RD-6.
  **Layman:** The same template logic is written twice.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-19.

- ✅ [CL-0264] **Duplicates page: three hand copies of the group card, and a hard-coded path.**
  Review type: Debt.
  templates/duplicates.html:33-67 name/email/phone cards differ only in
  title, icon and column; the name card inlines an SVG. :25 hard-codes
  /contacts/duplicates. Fix: loop over (key, title, icon); add a person icon
  to _macros.html; url_for('contacts.duplicates'). Proof test: refactor;
  duplicates tests.
  Severity: other. Batch: RD-6.
  **Layman:** The Duplicates page repeats itself three times.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-20, 04/RR-16.

- ✅ [CL-0265] **The confirm handler has unstated special cases.**
  Review type: Debt.
  static/app.js:99-117: form.submit() drops the clicked button's name/value
  and formaction (none of the four data-confirm buttons use them yet); var
  self shadows window.self. Fix: rename to button; use
  form.requestSubmit(button), or comment the limit. Proof test: harness case
  submits the button's value.
  Severity: other. Batch: RD-6.
  **Layman:** A later change to a confirm button could silently lose data.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-17; 04 tool gap app.js:102.

- ✅ [CL-0266] **The main app.js block bundles seven features, so one early error disables them all.**
  Review type: Debt.
  static/app.js:6-419: flash, modal, shortcuts, hamburger, bulk select,
  recently-viewed and card layout share one function; :278-282 admits the
  failure mode. Fix: per-feature blocks, modal and bulk select sharing
  askConfirm. Do after FE-2. Proof test: refactor; harness cases plus
  ESLint.
  Severity: other. Batch: RD-6.
  **Layman:** One small script error can switch off several page features at once.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-18; extends CL-0048.

- ✅ [CL-0267] **settings.html loops over a variable it never uses.**
  Review type: Debt.
  templates/settings.html:73 for key, pattern in date_formats.items() never
  uses pattern. Fix: loop over keys. Proof test: refactor; settings render
  tests.
  Severity: other. Batch: RD-6.
  **Layman:** A small leftover in a page template.
  Kind: refactor.
  Source: review-2026-12-12 04 tool gap (settings.html:73).

- ✅ [CL-0268] **base.html guards a value that is always present.**
  Review type: Debt.
  templates/base.html:23 tests contact_count is defined, though app.py:161
  always supplies it and the footer (:51) does not guard. Fix: drop is
  defined. Proof test: refactor; render tests.
  Severity: other. Batch: RD-6.
  **Layman:** A small leftover in a page template.
  Kind: refactor.
  Source: review-2026-12-12 04/RR-15.

- ✅ [CL-0269] **The merge page action row uses .actions inside a form, where the spec says .form-actions.**
  Review type: Codebase.
  templates/merge.html:98 is inside the form at :102; page-construction spec
  :241-242 requires .form-actions there (§8 says no structural change; note
  it in one line). Fix: change the class. Proof test: the merge preview test
  asserts class form-actions.
  Severity: other. Batch: RD-6.
  **Layman:** One page does not follow the layout rules the others use.
  Kind: review-fix.
  Source: review-2026-12-12 RC-28 (part); RC-F (merge.html:98).

- ✅ [CL-0270] **README promises "multiple emails and phones", but a contact holds one of each.**
  Review type: Document.
  README.md:19; templates/contact_form.html:57, :66 have one email and one
  phone input; extra values live only as custom fields Email 2/Phone 2 made
  by merge or import. Fix: reword to an email, a phone, and custom fields
  for more. Proof test: none (doc).
  Severity: other. Batch: DOC-1.
  Resolved (2026-12-22): README rewritten, commit c7a3bd2.
  **Layman:** The README says you can enter several emails and phones, but the form has room for one of each.
  Kind: doc-fix.
  Source: review-2026-12-12 VD-02; 05b set-aside (README.md:19).

- ✅ [CL-0271] **README says everything is "a single file" and never says how to back up.**
  Review type: Document.
  README.md:9 contradicts :71-72 (photos folder, token and secret key are
  separate, config.py:249); no backup word in README or DESIGN. Fix: say one
  database file plus a photos folder and settings beside it, and name what
  to copy to back up or move. Proof test: none (doc).
  Severity: other. Batch: DOC-1.
  Resolved (2026-12-22): README rewritten, commit c7a3bd2.
  **Layman:** The README does not tell you how to back up your contacts.
  Kind: doc-fix.
  Source: review-2026-12-12 05b/RR-07, 05b/RR-09.

- ✅ [CL-0272] **README gives the data folder only as ~/.config/... and leaves the Google credentials steps vague.**
  Review type: Document.
  README.md:71-72, :145-148: config.py:13 uses ~/.config/contact-list on
  every OS; README never names the Windows/macOS place, that it appears on
  first run, the rename to credentials.json, or the consent-screen/test-user
  step (console detail unverified). Fix: add those. Proof test: none (doc).
  Severity: other. Batch: DOC-1.
  Resolved (2026-12-22): README rewritten, commit c7a3bd2.
  **Layman:** Windows and Mac users cannot easily find their data, and Google setup steps are incomplete.
  Kind: doc-fix.
  Source: review-2026-12-12 05b/RR-01, 05b/RR-02, 05b/RR-05.

- ✅ [CL-0273] **README source-run and local-CI steps assume Linux and unnamed tools.**
  Review type: Document.
  README.md:89, :120, :172-174: local-ci.sh needs uv and extra Pythons
  (local-ci.sh:11-19), not named; source steps are Linux-only with no
  statement. Fix: say source-run is documented for Linux; name uv and the
  Python versions; say npm ci is optional for ESLint. Proof test: none
  (doc).
  Severity: other. Batch: DOC-1.
  Resolved (2026-12-22): README rewritten, commit c7a3bd2.
  **Layman:** Developer steps in the README leave out tools you need.
  Kind: doc-fix.
  Source: review-2026-12-12 05b/RR-03, 05b/RR-04.

- ✅ [CL-0274] **README configuration table uses an unexplained term and gives no way to set variables for the downloaded app.**
  Review type: Document.
  README.md:127-135: LWSM_MANAGED and 'external process manager' are defined
  nowhere; a double-clicked app has no obvious way to set an environment
  variable. Fix: define the term in a clause; say these are for advanced or
  managed launches and how to set one, or that the download reads only the
  Settings page. Proof test: none (doc).
  Severity: other. Batch: DOC-1.
  Resolved (2026-12-22): README rewritten, commit c7a3bd2.
  **Layman:** The settings table in the README uses jargon and does not say how to use it.
  Kind: doc-fix.
  Source: review-2026-12-12 05b/RR-06, 05b/RR-10.

- ✅ [CL-0275] **README does not say how to quit or restart without the tray, or how to update.**
  Review type: Document.
  README.md:61, :81: the Settings page has Restart and Shutdown
  (DESIGN.md:489) but the tray-failure text omits them; the update path is
  unstated (migrations keep data; end to end unverified). Fix: one sentence
  each. Proof test: none (doc).
  Severity: other. Batch: DOC-1.
  Resolved (2026-12-22): README rewritten, commit c7a3bd2.
  **Layman:** The README does not explain how to stop, restart or update the app without the tray icon.
  Kind: doc-fix.
  Source: review-2026-12-12 05b/RR-11, 05b/RR-12.

- ✅ [CL-0276] **README is silent on what a Google deletion does to a contact you did not edit.**
  Review type: Document.
  README.md:159-160 covers a Google-deleted contact you edited here, not an
  unedited one. Fix: read google_sync.py tombstone handling (about :634,
  :727) and add the sentence. Proof test: none (doc).
  Severity: other. Batch: DOC-1.
  Resolved (2026-12-22): README rewritten, commit c7a3bd2.
  **Layman:** The README does not say what happens to a contact deleted in Google.
  Kind: doc-fix.
  Source: review-2026-12-12 05b/RR-13.

- ✅ [CL-0277] **README project layout leaves out most modules.**
  Review type: Document.
  README.md Project layout: routes/merge.py, browser.py, importer.py,
  phoneutil.py, photos.py, server_control.py, tray.py and vcard.py are
  missing. Fix: add them, or label the list main files. Proof test: none
  (doc).
  Severity: other. Batch: DOC-1.
  Resolved (2026-12-22): README rewritten, commit c7a3bd2.
  **Layman:** The README map of the code is incomplete.
  Kind: doc-fix.
  Source: review-2026-12-12 05a/C1.

- ✅ [CL-0278] **The DESIGN file tree is badly out of date.**
  Review type: Document.
  DESIGN.md §5 Architecture tree lists 2 migrations (12 exist), 2 route
  modules (5), 2 test files (20+), and none of launcher, tray, vcard,
  importer, photos, settings, server_control. Fix: regenerate it, or point
  to README's layout. Proof test: none (doc).
  Severity: other. Batch: DOC-2.
  **Layman:** The design document shows an old map of the code.
  Kind: doc-fix.
  Source: review-2026-12-12 02 note (DESIGN.md:442); 05b set-aside.

- ✅ [CL-0279] **DESIGN header still says Version 1.0 Draft, and its version plan is out of step.**
  Review type: Document.
  DESIGN.md:3-5 says Version 1.0, Status Draft while APP_VERSION is 1.3.0
  and §8.3 says shipped; the approval line says 'before implementation
  begins'; :703-713 maps v1.1/v1.2/v2.0 to features already shipped. Fix:
  set version and status, make approval a standing rule, point the plan at
  CHANGELOG. Proof test: none (doc).
  Severity: other. Batch: DOC-2.
  **Layman:** The design document looks like an unapproved draft of an old version.
  Kind: doc-fix.
  Source: review-2026-12-12 05a/F5, 05a/F6; 05b set-aside.

- ✅ [CL-0280] **A DESIGN security table row is split by an unescaped pipe.**
  Review type: Document.
  DESIGN.md:467: the code span containing '| e' splits the row into 3 cells
  under a 2-cell header. Fix: escape the pipe or say 'the e filter'. Proof
  test: none (doc); check-doc-facts clean.
  Severity: other. Batch: DOC-2.
  **Layman:** A table in the design document displays wrongly.
  Kind: doc-fix.
  Source: review-2026-12-12 05c/F1.

- ✅ [CL-0281] **DESIGN testing standards contradict themselves on SQLite in tests.**
  Review type: Document.
  DESIGN.md §11 says unit tests use file-based SQLite, then real in-memory
  databases. Fix: read tests/conftest.py and make both bullets say what it
  does. Proof test: none (doc).
  Severity: other. Batch: DOC-2.
  **Layman:** The design document gives two different answers about test databases.
  Kind: doc-fix.
  Source: review-2026-12-12 05b set-aside (DESIGN.md:680 vs :682).

- ✅ [CL-0282] **DESIGN cites a push rule in CLAUDE.md that the project CLAUDE.md does not contain.**
  Review type: Document.
  DESIGN.md:234 says CLAUDE.md's push rule exempts a security fix; the
  project CLAUDE.md names no such exemption (it is a global rule). Fix: say
  'the global push rule', or state the project rule that local CI runs
  before every push. Proof test: none (doc).
  Severity: other. Batch: DOC-2.
  **Layman:** The design document points to a rule in the wrong file.
  Kind: doc-fix.
  Source: review-2026-12-12 05b set-aside (DESIGN.md:234).

- ✅ [CL-0283] **The sync spec promises lists of skipped and conflicting contacts that were never built.**
  Review type: Document.
  docs/specs/2026-07-02-two-way-google-sync.md §8.1, §11 and §12 promise
  named lists; SyncResult (google_sync.py:29-42) holds counts plus
  no_time_google names, and sync.html shows no list. Fix: amend the spec to
  the shipped report (building the lists would be a new feature). Proof
  test: none (doc).
  Severity: other. Batch: DOC-3.
  **Layman:** The sync design promises a list of skipped contacts the app never shows.
  Kind: doc-fix.
  Source: review-2026-12-12 lane D (routes/sync.py:91); 02 for-other-skills.

- ✅ [CL-0284] **Spec Status lines no longer match what shipped.**
  Review type: Document.
  docs/specs: system-tray-icon says Not yet implemented (shipped 1.1.0);
  import-export-merge says Draft (1.0.0); photo-thumbnails,
  page-construction, server-restart, standalone-launchers, two-way-sync,
  contact-photos, tray-delivery and the settings-page spec are stale. Fix:
  Implemented plus its release. Proof test: none (doc).
  Severity: other. Batch: DOC-3.
  **Layman:** The design notes say features are unbuilt that shipped long ago.
  Kind: doc-fix.
  Source: review-2026-12-12 05a/F1-F5; 05c/C2.

- ✅ [CL-0285] **Older specs describe code and a limit that no longer exist.**
  Review type: Document.
  system-tray-icon spec :158-207 names _open_when_ready and run_tray(server,
  port) (now run_tray(server, port, stopper)); tray-delivery spec :216-221
  states a run.sh limit CL-0078 removed; page-construction spec :202 cites a
  bare ':82' (now contact_form.html:81). Fix: amend in place or mark
  superseded. Proof test: none (doc).
  Severity: other. Batch: DOC-3.
  **Layman:** Some design notes describe code that has since changed.
  Kind: doc-fix.
  Source: review-2026-12-12 02 lane E; 02 for-other-skills; 05c/C4.

- ✅ [CL-0286] **CHANGELOG has malformed bold markers and prose before a category heading.**
  Review type: Document.
  CHANGELOG.md:432, 435, 437, 439, 498 start '- ****', rendering stray
  asterisks; prose sits before a category at :143-146 (1.2.1) and :407-408
  (1.0.0). Fix: '**' at those lines; put the prose under a heading. Proof
  test: none (doc); changelog lint clean.
  Severity: other. Batch: DOC-3.
  **Layman:** The change history shows stray symbols.
  Kind: doc-fix.
  Source: review-2026-12-12 05a lint notes.

- ✅ [CL-0287] **Released work with no CHANGELOG entry and no "no entry" note.**
  Review type: Document.
  CL-0091, CL-0094, CL-0096, CL-0109, CL-0110, CL-0127, CL-0129, CL-0101
  have commits but no CHANGELOG hit and no 'Release note' line; CL-0094
  (README CSV claim) is user-visible. Fix: add a line for CL-0094 under its
  release; mark the internal ones. Proof test: none (doc).
  Severity: other. Batch: DOC-3.
  **Layman:** The change history misses one change users could notice.
  Kind: doc-fix.
  Source: review-2026-12-12 05a/F7.

- ✅ [CL-0288] **ROADMAP item CL-0063 still lists a blocker after it was resolved.**
  Review type: Document.
  CL-0063 is shipped, 'Resolved (2026-09-28)', yet keeps 'Blocked-by: a live
  restart of a built AppImage' and a 'Remaining' note. Fix: edit through
  roadmap_log, never ROADMAP.md by hand. Proof test: none (doc).
  Severity: other. Batch: DOC-3.
  **Layman:** A finished roadmap item still says it is waiting on something.
  Kind: doc-fix.
  Source: review-2026-12-12 05a/F8.

- 💭 [CL-0289] **The tray adds about 34 MB of memory against a 30 MB idle target that is already missed.**
  Review type: Codebase.
  tray.py:90; DESIGN.md §7.1 'Memory at idle < 30 MB RSS'. Measured under
  xvfb: app 43 MB, 69 MB with pystray, 77 MB with the icon. Decision needed:
  keep the target (find the dominating import) or record the tray and Pillow
  path as an exception with these figures. Proof test: none, or a
  measurement script if the target is kept.
  Severity: other. Batch: considered.
  **Layman:** The app uses more memory than its design target, and the tray icon is the biggest part.
  Kind: perf.
  Source: review-2026-12-12 RC-31; perf P8 (tray.py:90).

- 💭 [CL-0290] **Undecided: switching to another Google account keeps the old account's links.**
  Review type: Codebase.
  google_sync.py:176-209 Disconnect keeps sync_state.sync_token and every
  google_id, so contacts linked to the old account are never created in a
  new one unless edited; what Google does with the old token is unknown.
  Decision needed: support account switching (clear links on disconnect) or
  document that it is unsupported. Proof test: per the decision.
  Severity: other. Batch: considered.
  **Layman:** If you connect a different Google account, your contacts may not copy to it.
  Kind: audit-fix.
  Source: review-2026-12-12 lane D open question (google_sync.py:176-209).

- ✅ [CL-0291] **Import drops new fields past 50 even when the matched contact already has some of them.**
  Review type: Codebase.
  routes/import_export.py _import_rows cuts a row to MAX_CUSTOM_FIELDS
  before models._fill_existing removes names the contact already has, so a
  new field late in a long row is dropped although there is room. Fix: let
  _fill_existing apply the limit for a matched contact. Proof test: a row of
  51 fields, 50 already on the contact and one new with room, keeps the new
  one.
  Severity: bug. Batch: BUG-2.
  Resolved (2026-12-22): import_contact applies the limit to the fields
  it will write. Tests: tests/test_models.py TestFieldCaps.
  **Layman:** Importing a very wide row onto an existing contact can leave out a field that would have fitted.
  Kind: fix.
  Source: code-quality-review-2026-12-22 sibling review of BUG-1.

- ✅ [CL-0292] **A vCard cut off before END:VCARD is reported as having no usable name.**
  Review type: Codebase.
  vcard.parse keeps a card only at END:VCARD, and _import_vcard_text calls
  every missing card "had no usable name". A truncated file loses its last
  contact with the wrong reason. Fix: finalise an open card at the end of the
  file and at the next BEGIN:VCARD, or word the warning for both cases. Proof
  test: a file with no END:VCARD imports the card or names the real reason.
  Severity: bug. Batch: BUG-2.
  Resolved (2026-12-22): the card is still skipped, since its last value
  may be half there; the summary now says "or were cut short". Tests:
  tests/test_import_routes.py TestImportFixes.
  **Layman:** If a contacts file is cut short, the last person is skipped with a misleading message.
  Kind: fix.
  Source: code-quality-review-2026-12-22 sibling review of BUG-1.

- ✅ [CL-0293] **Tags that differ only in the case of an accented letter become two tags.**
  Review type: Codebase.
  tags.name is unique under NOCASE, which folds A-Z only, so Élite and élite
  are stored as two tags. Names had the same fault (CL-0156). Fix: compare
  tags on a case-folded key. Proof test: tagging one contact Élite and
  another élite leaves one tag.
  Severity: bug.
  Resolved (2026-12-22): tags are matched on tag_keys.key, case-folded for
  every script, and pairs already stored are joined at the next start.
  Tests: tests/test_tags.py.
  **Layman:** Typing an accented tag in capitals creates a second copy of the tag.
  Kind: review-fix.
  Source: code-quality-review-2026-12-22 sibling review of BUG-2.

- ✅ [CL-0294] **Uploading a photo while a sync fetches the same contact's photo can lose the upload.**
  Review type: Codebase.
  _apply_photo (routes/contacts.py) and _store_person_photo (google_sync.py)
  each read the stored type, write a file, commit, then remove the old type.
  Interleaved, the upload removes the file the sync just wrote, or the row ends
  up naming a missing file. The race predates BUG-4. Re-reading the row after
  the commit does not close it. Fix: one lock per photo change, held from the
  read to the removal, never across the download. Proof test: run the two in
  that order; the row names a file that exists and the upload wins.
  Severity: bug.
  Resolved (2026-12-22): photos.change_lock covers every photo change, and
  a sync drops its download when the photo or the contact changed here
  meanwhile. Tests: tests/test_sync_races.py.
  **Layman:** If you change a photo at the very moment a sync is updating the same person, your new photo can be lost.
  Kind: review-fix.
  Source: code-quality-review-2026-12-22 sibling review of BUG-4.

- ✅ [CL-0295] **A contact deleted while it is being sent to Google comes back at the next sync.**
  Review type: Codebase.
  In google_sync._push_local_changes a contact deleted while createContact or
  updateContact is in flight still exists on Google, whose next delta returns
  it, and _upsert_person adds it again. The checks of CL-0173 run before the
  write only. Fix: when the row is gone after the write, store the
  resourceName, and have the next pull skip it once. Proof test: delete the
  row inside createContact and updateContact; the next sync adds nothing.
  Severity: bug.
  Resolved (2026-12-22): each write to Google is recorded in push_echoes,
  and the next completed pull does not add that contact again. A contact
  deleted between two syncs came back the same way; fixed too. Tests:
  tests/test_sync_races.py.
  **Layman:** If you delete someone at the very moment a sync is sending them to Google, they reappear after the next sync.
  Kind: review-fix.
  Source: code-quality-review-2026-12-22 sibling review of BUG-5.

- ✅ [CL-0296] **On Linux, a tray icon that cannot be drawn leaves the app running with no icon and no page.**
  Review type: Codebase.
  CL-0177 catches an error raised in pystray's setup callback. The GTK backend
  queues the drawing on its own loop (pystray/_util/gtk.py mainloop) and drops
  any exception there, so run_tray keeps blocking, for example when the temp
  folder is full. Fix: from the setup callback, queue a check on the same loop
  that the icon was drawn, and stop with an error if not; avoid pystray's
  private names where possible. Proof test: with the real backend and an
  unwritable temp folder, run_tray raises.
  Severity: bug.
  Resolved (2026-12-22): tray._check_drawn queues a check behind the
  drawing, and run_tray raises when the icon was not drawn. Proved on the
  real backend with an unwritable temp folder. Test:
  tests/test_launch_failures.py.
  **Layman:** On Linux, if the tray icon fails while being drawn, the app runs with nothing on screen to reach it.
  Kind: review-fix.
  Source: code-quality-review-2026-12-22 sibling review of BUG-6.

- ✅ [CL-0297] **The local Windows trial build still installs Python 3.12.7.**
  packaging/wine-setup.sh pins PYVER 3.12.7, while release.yml builds the
  real .exe on 3.15 since CL-0214, so the trial no longer matches it.
  Fix: move PYVER and its SHA-256 to the current 3.15 release and check that
  its installer runs under Wine; if it does not, add a DESIGN §3 row.
  Proof test: wine-setup.sh then build-windows.sh produce an .exe that
  starts.
  Severity: other. Batch: DEP-1.
  Resolved (2026-12-22). wine-setup.sh installs 3.15.3, pinned to the SHA-256
  python.org publishes. On a copy of the real Wine prefix, which held 3.12.7,
  wine-setup.sh and build-windows.sh gave an .exe that passes
  packaging/smoke_start.py under Wine 12.0-rc1.
  **Layman:** The practice Windows build on this computer uses an older Python than the real one.
  Kind: package.
  Source: found while doing CL-0214, 2026-12-22.

- ✅ [CL-0298] **A release build can pass while the app inside it is broken.**
  release.yml builds the three downloads but never starts them. Rehearsal
  run 51044629050 was green for Windows while /sync in its .exe answered 500
  (CL-0214). Fix: after each build, start the result with a scratch home, a
  fake unexpired token and PORT set, and require 200 from / and /sync.
  Proof test: the step fails on an .exe built without the python3t.dll line
  in packaging/contact-list.spec.
  Severity: other. Batch: DEP-1.
  2026-12-22: packaging/smoke_start.py runs at the end of each build job. On
  the Windows test PC it fails the .exe of run 51044629050, built without the
  python3t.dll line, and passes the one of run 51049714966. Left: a rehearsal
  run, the first to exercise the macOS step.
  2026-12-22: rehearsal run 51102802241 passed the new step on Linux and
  Windows. GitHub had no macOS runner and cancelled build-macos unstarted; it
  is queued again. Re-run with: gh run rerun 51102802241 --failed. Close this
  once build-macos is green, before any release.
  2026-12-22: attempt 3 of rehearsal run 51102802241 got a macOS runner, and
  build-macos passed: / and /sync both answered. All three builds are now
  checked this way.
  **Layman:** A download that does not work properly could be released, because nobody starts it first.
  Kind: test.
  Source: found while doing CL-0214, 2026-12-22.

## 1.1.1 — Correctness and hardening

Defects in what 1.1.0 already shipped. Nothing here adds capability, so none of
it changes what the app promises a user.

- ✅ [CL-0054] **Harden the restart-respawn against the launcher port-check race.**
  After CL-0052 repointed run.sh through launcher.py, the restart child (subprocess spawn of sys.argv[0]) now passes through launcher's _port_is_serving short-circuit. If the child checks the port before the parent's os._exit(0) releases it, the child opens a browser and exits, leaving no server running — a silent failure (the old app.py path failed loudly with 'Address already in use'). Effectively unreachable in practice (~microsecond os._exit vs ~100ms child startup) but worth hardening: e.g. have the restart child skip the short-circuit, or retry-with-backoff on the bind. Found by the CL-0052 final whole-branch review.
  Resolved (2026-09-25). The restart child carries
  CONTACT_LIST_RESTARTING=1; launcher._wait_for_restart_release removes
  it and polls the port every 50 ms, for up to 5 s, before the
  already-serving check. With no marker it returns without probing.
  Spec amendment gated first (restart spec loop 6: three lanes, one
  loop, 5 verified, 5 fixed). Tests proven red against each reverted
  part.
  **Layman:** A rare timing quirk on Restart could in theory leave the app closed instead of reopening; make Restart robust against it.
  Kind: fix.
  Source: in-session-2026-07-12 CL-0052 final-review.

- ✅ [CL-0063] **Restart respawns the AppImage from a mount that is being unmounted.**
  Frozen, both `sys.executable` and `sys.argv[0]` are the AppImage
  type-2 runtime's ephemeral mount. server_control spawns the child from
  that path and then `os._exit(0)`s the payload, at which point the
  runtime unmounts it -- so the child, a onedir bundle still paging in
  the stdlib, dies part-started. Two consequences ride along: because
  `sys.executable == sys.argv[0]` when frozen the command is the binary
  with its own path as argv[1], and re-exec'ing the old mount reloads the
  OLD code even when an update succeeded, which is the stated purpose of
  restart.

  QUEUED RATHER THAN FIXED: the remedy (prefer `$APPIMAGE`) changes what
  two invariants of docs/specs/2026-07-05-server-restart-control.md
  describe. INV-1 pins the respawn argv to `sys.executable` + `sys.argv`,
  and INV-3's port-rebind reasoning was verified on the source path only
  -- its own note records a port-5099 smoke test, which cannot have
  covered the frozen case. So this needs the spec amended and gated
  before the code moves, not an inline edit during a fix pass.

  Progress (2026-09-25): built, not yet live-verified. The spec
  amendment was gated (restart spec loop 6). server_control._respawn_command() re-runs $APPIMAGE when
  sys.executable lies under $APPDIR, otherwise sys.executable without its
  own path, and gives a frozen child browser._system_env() plus
  PYINSTALLER_RESET_ENVIRONMENT=1. A throwaway AppImage confirmed that
  the runtime sets APPIMAGE to the file's path. The installed PyInstaller
  6.20 bootloader reads the reset variable.
  Progress (2026-09-28): the user approved the AppImage build and a
  real restart test (about 17 GB free). Queued after the review-derived
  items and CL-0061's build; builds run one at a time.
  Resolved (2026-09-28): live-verified on a built AppImage. Launched
  with HOME, CONTACT_LIST_DB, port 5099, LWSM_MANAGED=1 and a recording
  xdg-open, all isolated. POST /settings/server action=restart twice:
  each time the listener moved to a new PID running from a NEW
  /tmp/.mount_* of the AppImage file, the old process was gone, and GET
  /contacts answered 200. Shutdown then left no listener and no process.
  No browser-open was recorded, and neither log carries an error. The
  real ~/.config/contact-list was untouched.
  **Layman:** Restarting the app from the tray or the Settings page probably kills it instead, on the Linux download most people use.
  Kind: fix.
  Source: review-code 2026-09-07 (process-lifecycle lane); queued by close-findings.

- ✅ [CL-0067] **Both exports buffer the whole database in memory, against DESIGN §7.2.**
  §7.2 requires streaming responses for CSV and vCard export, using
  generators rather than full in-memory buffers. Both do the opposite:
  `export_contacts` calls `.fetchall()`, the CSV route builds a
  `StringIO` and returns `getvalue()`, and `vcard.emit` assembles one
  string from a complete list. The vCard route additionally issues a
  `get_custom_fields` query per contact -- an N+1 that dominates a large
  export.

  The code is the wrong side here: §7.2's wording ("any future CSV/vCard
  export") predates the export shipping, and it shipped buffered.
  Resolved (2026-09-28): both exports stream via stream_with_context,
  the generator opening its own connection (Flask 3.1 closes the view's
  before the first chunk). vCard custom fields come from one LEFT JOIN
  grouped per contact. Spec amended and gated first (review-contract
  loop 1 in the spec's loop log). New tests proven red against the old
  code, and the grouping test against a broken grouping key.
  **Layman:** Exporting contacts builds the entire file in memory before sending it, which the design document says not to do.
  Kind: perf.
  Source: review-code 2026-09-07 (data-layer + routes-io lanes).

- ✅ [CL-0068] **Request-derived values reach loops and writes with no server-side bound.**
  Four sites, one subject. The choke-point pattern already exists in
  this codebase -- `_normalize_tags` enforces its caps in the model, so
  every caller gets them -- and these four skipped it:

    - `merge_apply` takes `cf_count` straight from the form and uses it
      as a loop bound, with no clamp.
    - `bulk_delete` takes an unbounded id list, each costing its own
      commit and a full orphan-tag anti-join.
    - `name`, `email`, `notes` and custom-field values have no
      server-side length limit at all; the only caps are the browser
      `maxlength` attributes, which a direct POST ignores.
    - The 50-custom-field cap lives only in the contact route, so the
      CSV/vCard import path reaches `import_contact` uncapped.

  Calibrated below the lanes' raw severity: this is a single-user
  localhost app, so the requester is the owner. The import path is the
  exception and keeps its weight -- that input is genuinely untrusted.
  Progress (2026-09-07): PARTLY done, deliberately not flipped.

  Done: the four core-field length caps and the fifty-custom-field limit
  now live in models.py and are applied at all three write sites, so the
  CSV and vCard import paths get them too -- that was the bypass this
  item was mainly about. merge_apply's cf_count is clamped to the same
  cap. Verified through import_contact as well as create_contact, with
  regression tests proven red.

  Still open: bulk_delete's id list is still unbounded, each id costing
  its own commit and a full orphan-tag anti-join.

  Note: the commit that landed this work cites CL-0067 in its subject and
  body. That is wrong -- CL-0067 is the buffered-exports item. The id was
  miscopied; the work described here is this bullet's. Recorded rather
  than rewritten, since the commit is already pushed.
  Resolved (2026-09-28): the last open part. bulk_delete now calls
  models.delete_contacts -- one transaction, one orphan-tag sweep, capped
  at MAX_BULK_DELETE (10,000, DESIGN §7.1's scale target); an over-cap
  request deletes nothing and says why. Photo files are unlinked after
  the commit, for contacts that existed only. Tests red on the old code;
  the photo test red against a broken ext lookup.
  **Layman:** A few form fields are trusted to be a sensible size without anyone checking.
  Kind: security.
  Source: review-code 2026-09-07 (routes-contacts + data-layer + routes-io lanes).

- ✅ [CL-0069] **Secret-key persistence and the config directory have gaps a fresh install can hit.**
  Four findings in `config.py`, one subject:

    - The secret-key write is read-then-write with no `O_EXCL` and no
      atomic rename. Two copies started at once on a fresh install each
      mint a different key and each truncate-overwrite; the loser then
      403s every POST -- the exact failure the persisted key was
      introduced to fix. A crash mid-write leaves a zero-byte file,
      which the read treats as absent and silently rotates the key.
    - The read catches `FileNotFoundError` only, so a `PermissionError`
      or a decode error escapes -- at import, before file logging is
      installed, on a build whose stdout is None. The app fails to start
      with no message anywhere.
    - `ensure_private_dir` chmods only the leaf, so the config directory
      itself is created 0755 by the nested caller. It is normally
      tightened as a side effect of persisting the secret key -- but
      that branch is skipped entirely when `SECRET_KEY` is set, which
      the README advertises, and DESIGN §8.1 tells the user to put
      `credentials.json` there.
    - `SECRET_KEY` from the environment has no length floor.
  Progress (2026-09-07): PARTLY done, deliberately not flipped.

  Done: the secret-key write is now a temp file plus os.link, so whoever
  wins owns the file and every other worker re-reads the winner's key --
  closing both the concurrent-first-run race and the zero-byte-file
  rotation. The read now catches OSError and UnicodeDecodeError rather
  than FileNotFoundError alone, so an unreadable key file no longer kills
  the app at import with no message on any surface. Verified with eight
  concurrent callers converging on one key; tests proven red.

  Still open, both from the same lane: ensure_private_dir chmods only the
  leaf, so the config directory itself is created 0755 by its nested
  caller -- and the branch that normally tightens it as a side effect is
  skipped entirely when SECRET_KEY is set, which the README advertises.
  And SECRET_KEY from the environment still has no length floor.
  Resolved (2026-09-28): the last two parts. create_app now locks the
  credentials dir to 0700 before making the photos dir inside it, so it
  no longer depends on the secret-key branch that SECRET_KEY skips. An
  env SECRET_KEY shorter than config.MIN_SECRET_KEY_LEN (32) is ignored
  with a warning and the stored key used -- a warning, not a raise, since
  this runs at import where a frozen build shows nothing. conftest's key
  lengthened to stay above the floor; the real ~/.config key was checked
  untouched by a full run. README's SECRET_KEY row corrected. Tests red
  on the old code.
  **Layman:** The file that keeps you logged in can be written twice at once on first run, and the folder holding your Google credentials is briefly readable by other users on the machine.
  Kind: security.
  Source: review-code 2026-09-07 (app-core lane).

- ✅ [CL-0070] **Google sync robustness: SSRF redirect, rate limits, and a lock held across a download.**
  Six findings in `google_sync.py`, one subject:

    - The photo host allow-list validates only the INITIAL URL.
      `urlopen` follows redirects by default, so a 3xx from an approved
      host to a local address is followed. The guard is the documented
      SSRF mitigation and does not survive a redirect. (The guard is
      otherwise sound -- userinfo, trailing-dot and confusable hosts all
      fail closed.)
    - No rate-limit handling anywhere: no `num_retries`, no 429 branch.
      The spec mandates a one-time bulk create of every local-only
      contact, which is exactly where the write quota trips.
    - The photo download runs inside the per-contact SAVEPOINT, holding
      the write lock across a network call with a socket timeout and no
      total budget.
    - The photo is re-fetched on every upsert; nothing stores the photo
      URL or an etag, so an unchanged photo is indistinguishable from a
      new one.
    - The deferral check precedes the deleted-tombstone check, so a
      tombstone for a locally-edited contact is skipped and consumed by
      that run's sync token, never redelivered. The local row survives
      as an orphan pointing at a deleted resource.
    - A transient network failure is indistinguishable from an invalid
      grant, so a temporary outage invites a full re-auth.
  Progress (2026-09-25): three of six done. Photo redirects are
  re-checked per hop; every People API call passes num_retries, and a
  rate-limit 403 no longer reads as a lost scope; photos are fetched
  after the page commits, with a whole-download time budget. The
  photo re-fetch finding is split out as CL-0088. Remaining: the
  tombstone-vs-deferral order (user decided 2026-09-25: keep the
  contact, unlink it, re-create it on Google) and telling a network
  outage apart from an invalid grant. Both change the two-way sync
  spec, so they go through its gate first.
  Resolved (2026-09-25). The last two findings are built. A
  tombstone is now checked before the deferral: a contact edited here is
  kept, unlinked, and re-created on Google in the same run (INV-9; the
  user chose this over deleting it). A token refresh that fails for a
  network or temporary reason raises GoogleUnreachable, so the token is
  kept, the Sync page still offers Sync, and a sync reports "Couldn't
  reach Google". Only a non-retryable RefreshError asks the user to
  reconnect. The spec amendment went through review-contract first
  (loop 6: three lanes, one loop at the user's instruction, 5 verified,
  5 fixed). Every new test was proven red against its reverted part. The
  photo re-fetch finding is CL-0088.
  **Layman:** The Google sync has several rough edges that show up on large address books or slow networks.
  Kind: security.
  Source: review-code 2026-09-07 (google-sync lane).

- ✅ [CL-0079] **Several smaller correctness and UI defects across routes, templates and the frontend.**
  Filed as one item because each is small and none needs a decision.
  The full lane reports carry the detail.

    - A photo write failure raises after the contact has already been
      saved, so the user sees an error page and cannot tell the contact
      was kept -- contradicting that function's own docstring.
    - A failed custom-field row vanishes from the re-rendered form, so
      the error names a field no longer on the page.
    - The edit form's error re-render omits the photo state, so a ticked
      "remove photo" is lost silently on resubmit.
    - The merge flow is a second copy of the contact-field validation
      that never received the email, phone and region normalisation the
      original has -- so merge can write values the contact form itself
      rejects.
    - The birthdays page is the only date in the app not rendered
      through the shared filter, so it ignores the user's chosen date
      format and depends on the server's locale.
    - Card view applies its masonry layout to the first group only on
      the duplicates page.
    - An armed confirmation button stays armed if navigation does not
      complete, so the next click submits unconfirmed.
    - Inline SVG icons are stamped repeatedly with three different
      class treatments, which is the drift the page-construction
      standard exists to stop, and the shared macro file holds only the
      page header.
    - Timezone lookups walk the whole zone database on every settings
      render and again per submitted value, uncached.
  Progress (2026-09-28): the four route items are done. Photo write
  failure: fixed earlier in 7341f43, now tested (red with the fix
  removed). A failed custom-field row stays on the re-rendered form. The
  edit form's error re-render keeps the photo and a ticked Remove. Merge
  calls validate_core_fields, the contact form's own checks, so it
  formats phones and rejects bad emails. Also done: the two production
  asserts in models.py the review's INDEX filed here. Still open: the
  birthdays date filter, masonry on the duplicates page, the armed
  confirm button, the repeated inline SVGs, and uncached timezone lookups.
  Resolved (2026-09-28): the rest. Birthdays render through a new
  day_month filter keyed on the user's date format (settings.
  DAY_MONTH_FORMATS, with a test pinning its keys to DATE_FORMATS).
  settings.timezones() caches the zone list (about 12 ms a walk,
  measured). Card masonry lays out every tbody on the duplicates page.
  The confirm handler arms only the re-click path, and an empty
  data-confirm no longer makes a control inert. The five repeated glyphs
  live in one icon() macro; every affected page rendered byte-identical
  before and after. The two JS fixes are verified by node --check and by
  reading only: the project has no JS test runner (CL-0084).
  **Layman:** A list of small things that are wrong but not urgent.
  Kind: ux.
  Source: review-code 2026-09-07 (all lanes); the Low tail.

- ✅ [CL-0082] **google-auth-httplib2's cap is looser than the 0.x rule DESIGN §3 now states.**
  §3 now says that on a `0.x` dependency the MINOR acts as the major,
  because 0.x makes no stability promise across minors. Under that rule
  `pystray>=0.19,<0.20` is a correct major cap and so is `ruff~=0.16.1`.

  `google-auth-httplib2>=0.2,<1.0` is not. It admits every 0.x minor up
  to 1.0, so an unreviewed breaking minor CAN land silently -- which is
  the thing the major cap exists to prevent, pointing the other way from
  the usual failure. We currently run 0.4.2 and latest is 0.4.2, so
  nothing is wrong today; the exposure is the next minor.

  NOT fixed inline because tightening a runtime pin changes what installs
  and wants its own verification, and this was found during a document
  review rather than a dependency sweep. The fix is either
  `>=0.4,<0.5` -- taking the current minor as the cap -- or a deliberate
  decision that this package's 0.x minors are safe, recorded as a comment
  in requirements.txt so the next sweep does not re-raise it.

  Do this at the next sweep, when the whole manifest is in hand, rather
  than on its own. §3's new step 6 greps the manifests for exactly this
  shape, so it will surface again if forgotten."
  Resolved (2026-09-28): requirements.txt now reads
  google-auth-httplib2>=0.4,<0.5 -- the current minor as the cap, per
  DESIGN §3's 0.x rule. Latest (0.4.2) is inside it; the dev venv was
  upgraded to it. local-ci green on 3.12/3.13/3.14.
  **Layman:** One dependency is allowed to update more freely than our own rule intends, so a change that breaks something could arrive without review.
  Kind: chore.
  Source: in-session-2026-09-07 (review-contract on DESIGN §3, second lane).

- ✅ [CL-0084] **The rest of the accessibility findings CL-0073 carried but did not fix.**
  CL-0073 bundled the confirm-dialog defect with six smaller ones. The
  dialog shipped on 2026-09-20; these did not, and they would have been
  invisible inside a bullet flipped to shipped.

    - The import page's file input and its column-mapping selects have no
      accessible labels.
    - The merge page's tags field has no label.
    - The merge page's radio group has no fieldset/legend, so the choices
      are announced without the question.
    - The sortable column headers carry no aria-sort, so the current sort
      is invisible to a screen reader.
    - The three single-character shortcuts have no modifier guard.
    - The selection count is not in a live region, so it changes silently.

  Also from CL-0073's close, and the reason it matters here: the project
  ships no JavaScript test runner, so the dialog's focus restore, focus
  trap and shortcut suppression rest on `node --check` and on reading
  alone. Adding a runner is a new dependency under DESIGN.md §3 and is a
  decision, not an edit. Settle that before the next JS-heavy
  accessibility change, or this item ships untested the same way.
  Resolved (2026-09-28): all six. Import file input and default-type
  select are labelled, each mapping select is named for its column; the
  merge tags field has a label and every merge radio group is a
  role=radiogroup labelled by its heading (kept visually as-is rather
  than converted to fieldset/legend); the sorted column carries
  aria-sort; shortcuts ignore Ctrl/Alt/Meta; the selection count is
  announced through an always-present role=status region, since the bulk
  bar is hidden until the first selection. Template tests red on the old
  markup. The two JS changes are verified by node --check and reading
  only -- the JS test runner question this bullet raised is still open
  and is put to the user.
  **Layman:** Several smaller screen-reader and keyboard problems are still there; the main one is fixed.
  Kind: accessibility.
  Source: in-session-2026-09-20 (split out of CL-0073 when its headline item shipped).

## 1.2.0 — The tray icon on the paths users run

New capability. The tray icon exists but does not reach the launchers people
actually start the app from.

- ✅ [CL-0059] **A working tray icon with Open / Restart / Quit, on the paths users actually run.**
  Requested 2026-08-06. NOTE for whoever picks this up: the menu itself is
  already written and shipped — tray.py:55-61 builds exactly "Open Contact
  List" (opens http://127.0.0.1:<port>), "Restart" (server_control.schedule)
  and "Quit" (server.shutdown + icon.stop), delivered by CL-0052. Do NOT
  rebuild it. The gap is delivery, not the feature: verified 2026-08-06 that
  the icon appears on NEITHER the from-source run NOR a locally built
  AppImage, because the GI/AppIndicator stack is installed only in the
  release workflow (CL-0057). Fix CL-0057 first, then confirm this one by
  observing a real icon rather than by reading tray.py. Acceptance: an icon
  is visible near the clock after ./run.sh on a stock desktop, its three
  items do what they say, and Quit releases the port (INV-1).
  Resolved (2026-09-28): verified on both paths, KDE Plasma (Wayland),
  isolated HOME/database/port 5099. ./run.sh and the built AppImage each
  registered an org.kde.StatusNotifierItem ('contact_list', owned by the
  serving PID) with Open Contact List / Restart / Quit. Clicked through
  dbusmenu Event: Open asked the browser (from source) and xdg-open
  (AppImage) for http://127.0.0.1:5099; Restart moved the port to a new
  PID in ~2 s, which re-registered exactly one icon, served 200 and
  opened no browser; Quit released the port (INV-1), removed the icon
  and left no process. No errors in either log. No code change was
  needed: CL-0057 had fixed delivery; this item is its verification.
  **Layman:** The app should show an icon near the clock with options to open it in the browser, restart it, or shut it down — and that icon needs to actually turn up, not just exist in the code.
  Kind: fix.
  Source: user-request-2026-08-06.

## 1.2.1 — Tidy-ups after 1.2.0

Small fixes and housekeeping found while shipping 1.2.0: the lint rules

to adopt, a verification note for sessions, and one layout defect.

- ✅ [CL-0062] **Decide which of ruff 0.16's 35 newly-flagged findings to adopt.**
  Context: pyproject.toml had no [tool.ruff.lint] select, so ruff used its
  implicit default. Ruff 0.16 widened that default, so the routine bump from
  0.15.21 to 0.16.1 turned a clean run into findings across sixteen rules that
  nobody had opted into. Resolved on 2026-08-06 by stating the historical set
  (E4, E7, E9, F) explicitly, so the tool tracks latest while the lint contract
  is a deliberate choice. Verified the explicit set still catches real defects
  (F401 unused import, F821 undefined name).

  This item is the follow-up question that split off: WHICH of the wider rules
  do we actually want? Measured with `ruff check . --output-format=concise` at
  0.16.1 with select unset:

  ```
  7 I001      import block un-sorted
  5 RUF059    unused unpacked variable
  5 BLE001    blind `except Exception`
  4 DTZ011    `date.today()` without a timezone
  2 UP037     redundant quotes in a type annotation
  2 UP017     `datetime.UTC` alias available
  2 LOG015    logging call on the root logger
  1 each      UP012, S310, RUF100, RUF012, PLW1510,
              LOG014, FURB162, EXE001, B017
  ```

  BLE001 is the one to be careful with: launcher.py's tray fallback is
  deliberately blind and should stay that way.

  Some look genuinely valuable (S310 flags a URL open, DTZ011 naive datetimes).
  Others would fight deliberate design. Treat this as a review of each rule
  family, adopting per-rule with a `# noqa` plus reason where the current code
  is right, NOT as a bulk autofix: thirteen are auto-fixable and seven more
  need --unsafe-fixes, which is exactly the shape that quietly changes
  behaviour.
  Resolved (2026-09-28): reviewed each rule at ruff 0.16.9 (48
  findings over 16 rules) and adopted all 16 plus S310 as named codes.
  Safe autofixes: I001, UP012/017/037, RUF100. By hand: three blind
  excepts in app.py narrowed to sqlite3.Error and now logged; two kept
  blind with a reasoned noqa (token probe; photo download, INV-5);
  root-logger calls moved to a module logger; exc_info=e in the 500
  handler; fromisoformat reads Z itself; check=False made explicit; the
  DTZ011 local date kept with a reason (tests exempt, same reason);
  google_auth.py made executable. Narrowing B017 exposed that
  test_failed_update_does_not_wipe_existing_custom_fields had stopped
  testing rollback (the model now rejects its bad value before any
  write); it now forces the failure with a temp trigger and goes red
  with the transaction removed.
  **Layman:** A newer version of our code checker suggests improvements it never used to mention. Worth reading through and picking the ones we want, rather than accepting or ignoring them wholesale.
  Kind: refactor.
  Source: in-session-2026-08-06 (dependency sweep; surfaced by the ruff 0.15 to 0.16 bump).

- ✅ [CL-0081] **Hand-verifying a launch needs the CONFIG dir isolated, not just the database.**
  CLAUDE.md's "Verifying a launch by hand" carries three traps -- poll
  for the port, background the server, intercept the browser-open. There
  is a fourth and it bites harder, because its damage lands outside the
  repository.

  CONTACT_LIST_DB isolates the database and NOTHING ELSE. PHOTOS_DIR,
  GOOGLE_CREDENTIALS_FILE, GOOGLE_TOKEN_FILE and the log all derive from
  config._CONFIG_DIR, which has no environment override. So a run that
  looks isolated because the database is:

    - writes uploaded photos into the user's real photos directory, and
    - on any page calling is_authenticated -- /sync is one -- REFRESHES
      AND REWRITES the user's real Google token, because _load_credentials
      calls creds.refresh() and _save_credentials writes it back.

  Both happened in this session. The photo files were orphans and were
  removed; the token rewrite is not reversible and was reported to the
  user. It is not damaging -- a refresh rotation is normal and the
  credentials still work -- but it is a live-credential side effect
  nobody asked for, and the standing rule is that a check needing a
  credential is an ask.

  The remedy is to set XDG_CONFIG_HOME to a scratch directory for any
  hand-verification run, which moves _CONFIG_DIR wholesale, rather than
  overriding CONTACT_LIST_DB alone. A frozen build needs this even more
  than a source run, because frozen also puts its database there.

  This belongs in CLAUDE.md's "Verifying a launch by hand" list, next to
  the other three. Filed here rather than edited straight in because
  adding it changes what a conformer does -- they would isolate a
  directory they do not isolate today -- which is rule 14's Yes branch
  and owes the review gate. Small edit, one gate; worth doing.
  Correction (2026-09-25): the remedy above is WRONG. config.py builds
  _CONFIG_DIR as os.path.expanduser('~/.config/contact-list') and never
  reads XDG_CONFIG_HOME, so setting it isolates nothing. What works is
  HOME=<scratch dir> AND CONTACT_LIST_DB=<scratch>/x.db, both set. Also:
  from source the default database is NOT under the config dir. It is
  contacts.db next to the code (config._default_db_path), which holds the
  user's real contacts. A seeding script that set HOME alone opened that
  file, and create_app ran migration 009 on it before an assertion stopped
  the run. No contact rows changed; the same migration runs on the next
  normal launch anyway. The CLAUDE.md edit this item proposes must name
  both variables, and should assert Config.DATABASE before create_app().
  Resolved (2026-09-28): CLAUDE.md's "Verifying a launch by hand" has
  the fourth bullet -- HOME and CONTACT_LIST_DB set together before
  config is imported, and an assertion on config._CONFIG_DIR and the
  database the app will open. Gated (docs/reviews/claude-md-loop-log.md
  loop 1), which also fixed the port-poll command's empty $1.
  **Layman:** A note for future sessions: testing the app by running it can touch your real Google login and photo folder unless the whole settings folder is pointed somewhere else.
  Kind: doc.
  Source: in-session-2026-09-07 (learned the expensive way during verify-delivery).

- ✅ [CL-0089] **The breadcrumb is spread across the full page width.**
  Seen in headless Chrome at 1280x800 while taking project-site
  screenshots (docs/screenshots/contact-detail.png, birthdays.png,
  new-contact.png). "Contacts", "/" and the page name sit at the left
  edge, the centre and the right edge instead of together at the left.
  Not investigated; likely a flex or grid rule on the breadcrumb list.
  Confirm in a normal browser window before fixing.
  Resolved (2026-09-28): cause was a bare `nav {}` rule (flex,
  space-between, padding, max-width) meant for the header bar, which also
  laid out the breadcrumb <nav> and the list page's navs. Scoped to
  `header > nav`; .alpha-nav now states the space-between it had
  inherited. Headless Chrome before/after at 1280 px: breadcrumb together,
  A-Z bar spread as before, tag filter now aligned with the page,
  pagination unchanged. A stylesheet test guards the scoping.
  **Layman:** The "Contacts / page name" trail at the top of each page is stretched across the whole width instead of sitting together.
  Kind: ux.
  Source: in-session-2026-09-25 (hub screenshots).

- ✅ [CL-0090] **The bulk-selection bar shows "0 selected" with nothing selected.**
  `.bulk-bar { display: flex }` out-specified the browser's own rule for the
  `hidden` attribute, so app.js setting `bulkBar.hidden = true` hid nothing.
  Fixed with `.bulk-bar[hidden] { display: none; }`, the pattern style.css
  already uses for `.form-actions`. Seen in headless Chrome before and after;
  a stylesheet test guards it.
  **Layman:** The "0 selected / Merge / Delete" bar on the contact list was always showing, even when no contacts were ticked.
  Kind: fix.
  Source: in-session-2026-09-28 (seen in the CL-0089 before/after screenshots).

- ✅ [CL-0091] **versioning-overrides.md names the packaged database's location but not the from-source one.**
  config._default_db_path() puts contacts.db in ~/.config/contact-list/
  when frozen (listed) and next to config.py from source (not listed) --
  where every ./run.sh user's contacts live. The CONTACT_LIST_DB override
  governs both and is not tied to the location either. versioning.md § 3
  now names "where that file lives on disk" as a candidate surface. The fix
  adds the location to the database bullet; it changes what a conformer
  calls MAJOR, so it runs the review gate first (one loop).
  Resolved (2026-10-02): the database bullet now says the file lives
  beside the code when run from source, and in the config folder in the
  downloadable builds. Gated by review-contract (one loop, 2 lanes); its
  three out-of-scope findings are CL-0096.
  Release note: none (versioning standard only).
  **Layman:** The list of things a release must not break forgets where the database lives when you run the app from source.
  Kind: doc-fix.
  Source: field pass for claude-config on versioning.md § 3, 2026-09-28.

## 1.2.2 — Tidy-ups after 1.2.0, with a working Linux build

1.2.1 was tagged but never published: its Linux build failed. 1.2.2 carries
everything in 1.2.1 plus the build fix.

- ✅ [CL-0098] **The Linux build pins a rolling AppImage runtime download, so an upstream rebuild breaks the release.**
  Upstream rebuilt type2-runtime's "continuous" asset on 2026-09-28. Its sha256
  no longer matched the pin, so the v1.2.1 release run's build-linux job failed
  (run 37005678988) and nothing was published. Fixed by pinning the dated
  release 20251108, the newest non-rolling one, with its sha256.
  **Layman:** The Linux download stopped building because a tool it fetches changed upstream; it now fetches a fixed version.
  Kind: fix.
  Source: in-session-2026-10-02 release v1.2.1.
  Lanes: packaging.

## No release depends on these

Internal hygiene — tooling coverage, CI paths, build noise, stale citations.
Each ships alongside whatever release comes next and holds none of them up. This
is a positive category, not a failure to decide: the items below were judged,
and the judgement is that no release waits on them.

- ✅ [CL-0061] **The gi-capable build venv makes PyInstaller emit 60 spurious "Hidden import not found" errors.**
  Introduced by CL-0057, verified on a real build 2026-08-06. Not breakage: the
  artefact is correct (dist/Contact-List/_internal/google/auth/__init__.py is
  present, and the built AppImage serves and registers its tray), so this is a
  diagnostics problem, not a functional one.

  Cause: `google` is a NAMESPACE package. Once run.sh creates the venv with
  --system-site-packages, google.__path__ gains /usr/lib64/python3.13/
  site-packages/google as its FIRST entry, and that directory has no `auth`
  subpackage. PyInstaller resolves the explicit hiddenimports entries against
  that first path, fails, and logs "ERROR: Hidden import 'google.auth' not
  found" plus 59 more. At runtime Python's namespace machinery searches every
  path entry, so `import google.auth` works (confirmed from ./venv/bin/python),
  and PyInstaller still collects the package via the normal dependency graph
  from google_sync.py, which is why the bundle is complete.

  Why it matters despite being harmless: CL-0057 itself was diagnosed by
  spotting ONE "ERROR: Hidden import 'gi.repository.DBus' not found" line in
  build output. Sixty false ones of the same shape make the next real one
  invisible. That DBus line is now gone (verified: the hidden import analyses
  cleanly), so the regression this replaces is fixed, but the signal it lived
  in is degraded.

  Likely fix: give PyInstaller the venv's site-packages ahead of the system one
  (a --paths argument, or pathex in packaging/contact-list.spec) so the
  namespace package resolves venv-first. Verify by counting "ERROR: Hidden
  import" lines in a clean build: 60 today, expected 0. Do NOT "fix" it by
  dropping --system-site-packages, which would reintroduce CL-0057.
  **Layman:** The AppImage builds correctly, but the build now prints 60 scary-looking errors that are not real — and that noise could hide a genuine one next time.
  Kind: fix.
  Source: in-session-2026-08-06 (CL-0057 implementation, found by reading the build log).
  Progress (2026-09-07): still open, but two routes are now ruled out by
  measurement rather than reasoning, and the bullet's own diagnosis needs
  correcting.

  The cause is not path ORDER. The distro ships site-packages/google as
  a REGULAR package (an `__init__.py` calling pkgutil.extend_path), and
  under PEP 420 a regular package found anywhere on sys.path beats the
  namespace portions on earlier entries. So `google` resolves to the
  distro copy regardless of ordering.

  Ruled out: (a) the `pathex` / `--paths` fix this bullet proposes --
  tried, still sixty errors, because ordering is not the lever;
  (b) dropping `google.auth` from the spec's collect_all loop on the
  grounds that the dependency graph collects it anyway -- it does not.
  That silences all sixty errors and produces a bundle with no
  _internal/google/ directory at all.

  The bullet's premise that this is "not breakage" was half right. The
  artefact was NOT correct: the sixty lines were hiding a genuinely
  missing `google.oauth2`, which made /sync return 500 in the frozen app.
  That is fixed and recorded as CL-0080; this item is now only about the
  remaining log noise.

  Untried ideas for whoever takes it: a PyInstaller hook that resolves
  the namespace portions explicitly, or filtering the unresolvable
  entries out of hiddenimports after collect_all returns.
  Resolved (2026-09-28): the spec now drops google.auth / google.oauth2
  names from hiddenimports after collect_all. Those modules ship as .py
  DATA files (collect_all's include_py_files defaults to True; 60 + 18
  files in the bundle, matching the errors one for one), so Analysis
  never needed them. Measured on two real builds: "ERROR: Hidden import"
  lines 78 -> 0, the other 7 WARNING lines unchanged, and the dist
  tree's 19,813 files identical in name and size before and after.

- ✅ [CL-0065] **DESIGN §6 covers input handling only; nothing states an output-encoding rule.**
  The CSV formula-injection fix landed in code (`_csv_safe`), but §6.1
  is entirely about the inbound direction, so nothing tells the next
  person writing an export to neutralise anything. The same gap covers
  vCard emission and any future export format.

  QUEUED RATHER THAN FIXED: adding the rule changes what a conformer
  writes, which is rule 14's Yes branch, so it needs `review-contract`
  rather than an inline edit during a fix pass.
  Resolved (2026-09-28): DESIGN §6.4 Output Handling states the escaping
  for HTML, CSV and vCard, requires a new export format to ship its own
  escaping with a hostile-value test, and keeps contact data out of
  headers. Gated: review-contract loop 1, recorded in
  docs/reviews/design-md-loop-log.md. The gate found models.
  valid_field_name accepted a trailing newline (fixed: fullmatch, test
  red first) and two older §3/§7.2 contradictions, all fixed.
  **Layman:** Our security standards say how to handle data coming in, but not how to make it safe on the way out.
  Kind: security.
  Source: review-code 2026-09-07 (routes-io lane); queued by close-findings.

- ✅ [CL-0074] **DESIGN §9's route table is missing a third of the shipped routes.**
  Three lanes found this independently, each from a different side.
  Absent from §9: the birthdays page and the import page -- both
  TOP-LEVEL NAV ITEMS -- plus import apply, vCard export, bulk delete,
  merge preview and merge apply. §9.1 also omits the `ref` parameter,
  and its stated "default 50" for page size is really the user's
  Settings value.

  The document is the wrong side: §13 already marks the work shipped.
  A favourites spec from July recorded the gap as pre-existing and it
  was never closed.

  This is a contract document, so the edit runs rule 14's test before it
  lands.
  Resolved (2026-09-28): §9 now carries every route in the app's
  url_map (the missing eight added); §9.1's defaults name the Settings
  values; ref is described with the routes that take it.
  **Layman:** The design document's list of web addresses the app answers is well out of date.
  Kind: doc-fix.
  Source: review-code 2026-09-07 (routes-contacts, routes-io and templates lanes).

- ✅ [CL-0076] **Five production modules are outside mypy's file list, including both untrusted-text parsers.**
  `[tool.mypy]`'s `files` list omits `importer.py`, `photos.py`,
  `server_control.py`, `tray.py` and `vcard.py`. Three lanes noticed
  independently, and the sharpest framing is that the two modules
  parsing untrusted text are the two never type-checked -- `vcard.py`'s
  heterogeneous dicts being exactly what mypy is good at.

  Adding them may surface a batch of errors, which is why this is its
  own item rather than a line in a fix pass.

  Same subject, from the same lanes: no route function carries a return
  annotation, and several helpers take untyped parameters, against
  CLAUDE.md's "type hints on all signatures". Neither tool catches it as
  configured -- ruff selects a narrow set with no ANN rules, and mypy
  runs without `disallow_untyped_defs`. Widening the ruff select is
  already tracked separately, and BLE001, PLW1514 and PTH would each
  have caught findings this sweep found by hand.
  Progress (2026-09-07): PARTLY done, deliberately not flipped.

  Done: all five modules -- importer.py, photos.py, server_control.py,
  tray.py and vcard.py -- are in mypy's file list. The checked set went
  from seventeen files to twenty-two with zero new errors, so they were
  correctly annotated all along and simply never checked. A comment on
  the list now says a new module belongs there on the day it is written.

  Still open: the other half of this item. No route function carries a
  return annotation and several helpers take untyped parameters, against
  CLAUDE.md's requirement of type hints on all signatures. Neither tool
  catches it as configured -- ruff selects no ANN rules and mypy runs
  without disallow_untyped_defs. Turning either on is the real fix and is
  its own piece of work.
  Resolved (2026-09-28): the second half. All 51 unannotated functions
  (every route, the form and photo helpers, the google_sync push/pull
  helpers, app.py's hooks) now carry full signatures -- routes return
  flask.typing.ResponseReturnValue, untyped Google objects are Any. mypy
  now runs with disallow_untyped_defs and disallow_incomplete_defs, so
  the rule is enforced rather than reviewed. local-ci green on
  3.12/3.13/3.14 under the pinned mypy.
  **Layman:** The type checker skips five of our files — including the two that read files other people send us.
  Kind: chore.
  Source: review-code 2026-09-07 (five lanes).

- ✅ [CL-0077] **JavaScript, templates and the PyInstaller spec are analysed by no tool at all.**
  Reported as a gap in the static-analysis tool set rather than as a
  review win, because a tool should have decided each of these:

    - There is no `package.json`, so no JavaScript row is ever selected
      and `static/app.js` is checked by nothing. A linter would have
      found a variable declared twice in one scope, a second IIFE
      missing `'use strict'`, and a deprecated scroll alias.
    - No template-aware or HTML-aware tool runs, and the semgrep packs
      used are Python-only, so the Jinja templates are checked by
      nothing.
    - `packaging/contact-list.spec` is Python that neither ruff nor
      mypy recognises by extension. Under the project's own selected
      rule set every PyInstaller-injected global in it would raise an
      undefined-name finding.

  Remedy is a decision about tooling, not an edit: adding a JS linter
  means adding a Node toolchain to a project that deliberately has no
  build step, which is a trade worth making deliberately.
  Decided by the user (2026-09-28): add both, dev-only -- ESLint for
  static/app.js (a Node toolchain for development and CI only) and djlint
  for the templates, run by local-ci and CI. Nothing ships in the app. A
  JS test runner (CL-0084's open question) can follow the same route.
  Resolved (2026-09-28): ESLint 10 (recommended + strict:function) on
  static/, djlint --lint on templates, and ruff now reading
  packaging/*.spec with PyInstaller's five injected names as builtins.
  Wired into ci.yml (djlint in the Python matrix, a js-lint job on Node
  LTS) and mirrored in local-ci.sh, which fails if npm is missing. First
  run's findings fixed: a redeclared var, two unused catch bindings, an
  IIFE without 'use strict', five buttons with no type, an extra blank
  line. H023 (entity refs) ignored as style; the restart page's
  deliberate meta refresh is disabled inline. Each new check proven red
  on a planted defect.
  **Layman:** Our automated checks cover the Python and shell code but not the browser code, the page templates, or the packaging script.
  Kind: chore.
  Source: review-code 2026-09-07 (frontend-js, templates and shell-ci lanes); gap in check-code's tool set.

- ✅ [CL-0078] **Shell and CI: several failure paths report success.**
  The two worst findings in this lane -- the push gate silently skipping
  CI, and the cached test environment never updating -- were fixed on
  2026-09-07. What remains, same subject:

    - `run.sh` omits the `--ignore-installed` its own venv-creation step
      uses, so a dependency the distro also ships is borrowed from the
      system rather than taking our pinned version.
    - `run.sh` runs under `set -e` with an unconditional per-launch pip
      install, so with PyPI unreachable an app that worked yesterday
      will not start at all.
    - `check-version-drift.sh` fails closed on a malformed version, but
      under `set -e` a failed extraction exits before its own diagnostic
      can print, so the messages naming the problem are unreachable.
    - The interpreter-search prologue is duplicated three ways across
      the packaging scripts and only one copy has the empty-interpreter
      guard the tray spec explains.
    - `wine-setup.sh` runs a downloaded installer with no integrity
      check, and re-runs a cached copy unverified -- while the Linux
      build script establishes the project's own pattern of pinning a
      checksum and re-verifying every run.
    - The push hook decides docs-only from the commits being pushed but
      runs the gate against the working tree.
    - Nothing makes the release path depend on CI, which triggers on
      branch pushes only -- so a tag push publishes binaries without
      ever running the checks.
  Resolved (2026-09-28): all seven. run.sh installs with
  --ignore-installed only the requirements with no venv-local copy (a
  system-only PyYAML was detected) and warns instead of stopping when the
  sync fails offline (reached launch with PIP_NO_INDEX=1).
  check-version-drift.sh's diagnostics are reachable (old script: rc 1,
  no message). packaging/find-python.sh is the one interpreter search,
  with the empty guard, sourced by all three build scripts. wine-setup.sh
  pins the installer's SHA-256 (a copy matching python.org's MD5) and
  re-verifies every run. pre-push refuses a dirty tree or a non-HEAD
  push. release.yml calls ci.yml (now workflow_call) and every build
  waits on it.
  **Layman:** A few of our build and launch scripts carry on as if nothing went wrong when something did.
  Kind: fix.
  Source: review-code 2026-09-07 (shell-ci lane).

- ✅ [CL-0083] **A spec cites a models.py line number that was already wrong.**
  docs/specs/2026-07-01-import-export-merge-design.md cites the
  non-empty email guard as `models.py:196`. At the commit before
  CL-0066 that guard was on a different line entirely, so the citation
  was already stale -- CL-0066 did not break it and did not fix it.

  The claim itself is still true: find_all_duplicates does carry that
  guard, and CL-0066 left the email branch alone. Only the locator is
  wrong.

  Remedy: name the symbol instead of the line, matching the convention
  CL-0058 applied to the other spec citations. Check the same document
  for other line-number citations while there.
  Overlap (2026-09-21): this is one instance of the class CL-0087 now
  covers -- a spec citing a source line number. Left as its own item
  pending a decision to merge. Whichever survives, the remedy is the
  same: name the symbol.
  Resolved (2026-09-28) with CL-0087: the import/export spec names
  models.find_all_duplicates (the guard is still there, checked) instead
  of a line number. The same passage's quoted field-name regex was also
  stale and now names valid_field_name's whole-string match.
  **Layman:** A design document points at a line number in the code that has not been that line for a long time.
  Kind: doc-fix.
  Source: in-session-2026-09-20 (found while working CL-0066).

- ✅ [CL-0087] **Specs cite source line numbers throughout, which the drive-level rule forbids.**
  The drive-level CLAUDE.md forbids line numbers in documents: name the
  symbol, the heading or the file instead. Specs across docs/specs/ still
  cite them — `models.py`, `config.py`, `routes/contacts.py`, several
  templates and several tests among them.

  These differ from the ones CL-0086 fixed. Those pointed past the end of
  the file, so they were provably wrong. These may still resolve today and
  are merely stale-prone, which makes this a sweep rather than a defect
  fix. Naming the symbol is the same remedy either way.

  Out of scope: docs/reviews/ lane reports. A dated review record says what
  a reviewer saw on that date and is not edited afterwards.
  Resolved (2026-09-28): every file:line and DESIGN.md:NN citation in
  docs/specs/ now names a symbol, selector, test or section instead --
  across seven specs, zero left by the same search. Where a named symbol
  replaced a line, the claim beside it was re-checked against the code.
  **Layman:** Many design documents point at numbered lines in code files. Those numbers drift every time the code is edited, so they quietly stop meaning anything.
  Kind: doc-fix.
  Source: check-doc-run-2026-09-21.

- ✅ [CL-0088] **Google sync re-downloads every contact's photo on every sync.**
  Split out of CL-0070 at the user's instruction (2026-09-25).
  Nothing stores the photo's URL or etag, so an unchanged photo cannot
  be told apart from a new one and each pulled contact's photo is
  fetched again. The fix stores the Google photo URL per contact (a
  new column, so a migration) and skips the fetch when it is unchanged.
  The photo spec's out-of-scope list already names this as "photo etag
  diffing on re-sync".
  Resolved (2026-09-28): built to the gated photo spec (loop 1 in its
  log). migrations/010_photo_sources.sql adds contact_photo_sources; the
  sync skips a photo whose URL matches the stored source while the DB
  row and the file both exist, and records the URL after a successful
  store; a manual upload or removal clears it. Tests red on the old code,
  each part proven by breaking it. Unverified: whether Google keeps an
  unchanged photo's URL stable between syncs (no credentials here); if
  not, sync fetches as before.
  **Layman:** Every sync downloads all your contacts' photos again, even ones that haven't changed.
  Kind: perf.
  Source: review-code 2026-09-07 (google-sync lane), split from CL-0070.

## Unplaced

Items that cannot be given a version yet, each with the reason on the bullet. An
item sits here because placing it would be a guess, never because nobody looked.

- ✅ [CL-0075] **vCard export loses standard fields to a private property, and drops them on import.**
  Four findings, one subject -- all about fidelity to other software
  rather than to ourselves:

    - Birthday, address and organization are modelled as first-class
      concepts in DESIGN §8.2 and named explicitly in the Google sync
      code, yet every custom field exports as a private `X-CL` property
      no other consumer reads. The import side is the mirror: inbound
      `BDAY` and `ADR` match no branch and are dropped. Round-trips
      within this app, loses the data to every other app.
    - A company card emits no `N` property, which RFC 2426 makes
      REQUIRED in vCard 3.0; strict consumers reject the card.
    - `emit` never folds long lines, which RFC 6350 says it SHOULD. The
      import side unfolds correctly.
    - The parser ignores `ENCODING=QUOTED-PRINTABLE`, which Android
      exports still use heavily. The module docstring scopes itself to
      3.0/4.0, so the code matches its own contract -- whether the
      contract should widen is a product call.

  The group-prefix and CR-escaping halves of this lane's findings were
  fixed on 2026-09-07 and are not part of this item.
  Open decision (2026-09-21), blocking release placement: does the
  import side keep reading the private X-CL properties after export
  switches to standard BDAY/ADR/ORG? Keeping them is a minor -- new
  capability, every vCard exported from 1.x still loads. Dropping them
  is a major, because those files stop round-tripping. The work cannot
  be scheduled until this is answered, and it is the only open item in
  that position.
  Decided by the user (2026-09-28): import keeps reading the private X-CL
  properties after export moves to BDAY/ADR/ORG, so every 1.x export still
  loads and this ships as a minor. Also decided: widen the parser to
  handle ENCODING=QUOTED-PRINTABLE (Android exports).
  Resolved (2026-09-28): built to the gated spec (loop 2 in its log).
  Export: birthday/address/organization as BDAY/ADR/ORG with an X-LABEL
  param (non-date birthdays and a company's organization stay X-CL);
  company cards carry N:;;;;; lines fold at 75 octets without splitting a
  character. Import: BDAY/ADR/ORG read (BDAY normalised to the stored
  forms), X-CL still read, standard property wins case-insensitively,
  foreign X-LABELs validated, quoted-printable decoded including soft
  breaks. Each part proven by breaking it. Still unverified: whether other
  readers accept BDAY:--MM-DD in a 3.0 card; needs a target app.
  **Layman:** Birthdays and addresses exported from here are not recognised by other contact apps, and theirs are ignored by ours.
  Kind: fix.
  Source: review-code 2026-09-07 (routes-io lane).

- 🚫 [CL-0032] **Consider SQLite FTS5 for full-text search if the contact count grows large.**
  Search uses LIKE '%term%' (leading wildcard), which cannot use any index and always full-scans; the idx_contacts_email/phone indexes only help exact-match/dedup paths, not substring search. At the current single-user scale (~330 rows) this is sub-millisecond, so this is deferred. If N reaches the thousands, add an FTS5 virtual table (contentless, synced via triggers) over name/email/phone/notes/custom_fields. Pairs with CL-0025 (search notes + custom fields). NOTE: WAL mode, synchronous=NORMAL, 8MB cache, temp_store=MEMORY, busy_timeout, and indexes on all filter/sort/join columns are already in place (db.py + migrations) — the DB is otherwise well-tuned.
  **Layman:** If the address book ever grows to many thousands of contacts, switch the search to a proper text index so it stays instant.
  Kind: perf.
  Source: in-session-2026-07-01.
  Promoted considered->planned (2026-07-02): though the maintainer's own contact count is small, other users may have thousands of contacts where the current LIKE-based search degrades. Worth implementing for general users. FTS5 is bundled with SQLite (no new dependency).
  Unplaced (2026-09-21): worded as a conditional investigation --
  consider FTS5 *if* the contact count grows large. A condition nobody
  has met commits to no release, so there is no version to name. It
  leaves this section when the condition is met or the item is rewritten
  as work.
  Dropped (2026-09-28, user decision the same day): measured at DESIGN
  §7.1's scale -- 10,000 contacts with notes and custom fields -- the
  LIKE search took 7.5-10.3 ms median (max 15 ms) across five terms, and
  the whole /contacts?q= page 18.7 ms, against the 200 ms target. FTS5
  would save milliseconds nobody sees and add triggers and a migration.
  Reopen if a real user reports slow search.

## Planned Features

- ✅ [CL-0001] **Add a Settings page.**
  Foundation for the per-user preferences below. Single-user app, so persist settings in a small settings table (or a JSON file in the config dir) and load them into app config / template context. Add a /settings route + nav link.
  **Layman:** A dedicated page where you can change how the app looks and behaves.
  Kind: feature.
  Source: user-request-2026-06-30.
  Resolved (2026-07-01): Settings page shipped on feat/settings-page (subagent-driven build, 98/98 tests, whole-branch review clean).

- ✅ [CL-0002] **Let the user pick their timezone on the Settings page.**
  Timestamps are stored ISO-8601 UTC (correct). Add a timezone preference and convert for display in the friendly_date filter. Depends on the Settings page.
  **Layman:** Show dates and times in your own timezone instead of UTC.
  Kind: feature.
  Source: user-request-2026-06-30.
  Resolved (2026-07-01): timezone preference applied in friendly_date.

- ✅ [CL-0003] **Let the user choose their preferred date format on the Settings page.**
  Drive the friendly_date Jinja filter (app.py) from a stored format preference instead of the hardcoded '%d %b %Y, %H:%M'. Depends on the Settings page.
  **Layman:** Choose how dates look, e.g. 30 Jun 2026 vs 06/30/2026.
  Kind: feature.
  Source: user-request-2026-06-30.
  Resolved (2026-07-01): date-format preference (DATE_FORMATS) applied in friendly_date.

- ✅ [CL-0004] **Add theme options (light/dark/color schemes).**
  Partial groundwork exists (a theme-init script + data-theme-choice hooks in static/app.js). Formalise it on the Settings page with persistence and a CSS-variable palette. Keep CSP-compatible (no inline script).
  **Layman:** Switch between light and dark mode and pick an accent colour.
  Kind: feature.
  Source: user-request-2026-06-30.
  Resolved (2026-07-01): theme now server-rendered from settings; browser-only theme JS removed.

- ✅ [CL-0005] **Add layout options (density / list vs card view).**
  Per-user layout preference applied via a body class + CSS. Depends on the Settings page.
  **Layman:** Choose a compact or roomy layout, and list or card view for contacts.
  Kind: feature.
  Source: user-request-2026-06-30.
  Resolved (2026-07-01): density + list/card layout via body classes.

- ✅ [CL-0006] **Make the default phone region a user setting.**
  DEFAULT_REGION is hardcoded to 'ZA' in routes/contacts.py and google_sync.py. Expose it as a setting so phonenumbers parses/formats for the user's country.
  **Layman:** Pick your country so phone numbers are understood and formatted correctly.
  Kind: enhancement.
  Source: in-session-2026-06-30 suggested.
  Resolved (2026-07-01): phone region is now a user setting, threaded into phoneutil.

- ✅ [CL-0007] **Add further user settings: contacts-per-page, default sort, default new-contact type.**
  CONTACTS_PER_PAGE already exists as a config constant; expose it plus default sort column/direction and default contact type on the Settings page.
  **Layman:** Small conveniences: contacts per page, default sort order, and whether new contacts default to person or company.
  Kind: feature.
  Source: in-session-2026-06-30 suggested.
  Resolved (2026-07-01): per-page, default sort/dir, and default new-contact type are settings consumed by the contact list & form.

- ✅ [CL-0022] **Import contacts from a CSV file.**
  Mirror the existing CSV export. Map Name/Type/Email/Phone/Notes columns and reuse create_contact + _validate_form + find_duplicates so imported rows get the same validation and duplicate warnings as manual entry.
  **Layman:** Let the user bring contacts in from a spreadsheet, not just export them.
  Kind: feature.
  Source: in-session-2026-07-01.
  Shipped 2026-07-01. CSV import with column-mapping + learned profiles (import_profiles), additive dedupe. Spec: docs/specs/2026-07-01-import-export-merge-design.md.

- ✅ [CL-0023] **Support vCard (.vcf) import and export.**
  Add a .vcf export alongside export_contacts, and a .vcf import path. vCard is the universal interchange format for phones/Apple Contacts/Thunderbird.
  **Layman:** Read and write the standard contact-card format that phones and mail apps use.
  Kind: feature.
  Source: in-session-2026-07-01.
  Shipped 2026-07-01. Hand-rolled vcard.py (3.0/4.0 parse, 3.0 emit), X-CL custom-field round-trip, no new dependency.

- ✅ [CL-0024] **Add a merge action to the duplicates page.**
  The duplicates page is read-only today. Add a merge: keep one contact, fold in the other's non-empty fields + custom_fields, then delete the loser. Wrap in a transaction.
  **Layman:** Let the user combine two duplicate contacts into one from the duplicates screen.
  Kind: feature.
  Source: in-session-2026-07-01.
  Shipped 2026-07-01. Field-level merge on the Duplicates page (merge_preview/merge_apply), atomic via merge_contacts + _write_contact.

- ✅ [CL-0025] **Extend search to cover notes and custom fields.**
  _build_contact_query searches name/email/phone only. Add notes to the LIKE clause and a subquery/EXISTS against custom_fields so a value stored in a custom field is findable.
  **Layman:** Make the search box also look inside notes and custom fields, not just name/email/phone.
  Kind: enhancement.
  Source: in-session-2026-07-01.
  Resolved (2026-07-01): search now covers notes and custom field values via an OR + custom_fields subquery in _build_contact_query. Field values matched, not field names (merge-created "Phone 2"/"Email 2" would otherwise make "phone" match every merged contact). Tests in tests/test_models.py::TestListContacts.

- ✅ [CL-0026] **Support contact photos/avatars.**
  Google People API returns a Google-hosted photo URL per contact. Options: (a) store the remote URL on sync and widen CSP img-src to the Google host, or (b) download to a private dir and serve locally (keeps CSP tight, works offline). Also allow local upload. Design decision -> needs a short spec (cold-eyes) before implementing.
  **Layman:** Show a real photo for each contact like your phone does.
  Kind: feature.
  Source: in-session-2026-07-01.
  Resolved (2026-07-02): local photo storage + Google-sync download + manual upload. Files under PHOTOS_DIR (0700), only ext in DB (contact_photos table); magic-byte validation (JPEG/PNG/GIF/WebP, SVG rejected), 4 MiB cap under the 5 MiB request ceiling; served same-origin so CSP is unchanged. Spec docs/specs/2026-07-01-contact-photos-design.md passed 5-loop /cold-eyes. 228 tests pass (+34).

- ✅ [CL-0033] **Push local contact changes back to Google (two-way sync).**
  Today google_sync.py is import-only (pull). Two-way sync needs: (1) the read-WRITE scope 'https://www.googleapis.com/auth/contacts' instead of the current 'contacts.readonly' in google_auth.py + google_sync.py -> forces a re-consent; (2) People API writes: createContact / updateContact (updatePersonFields + the stored etag for optimistic concurrency) / deleteContact; (3) conflict handling when both sides changed (etag mismatch) -- last-write-wins vs prompt; (4) tracking which local rows are Google-linked (google_id already exists) vs local-only. Non-trivial and touches auth + data integrity -> needs a spec (cold-eyes) before build."
  **Layman:** Right now Google Sync only pulls contacts in. This would also send your edits, new contacts, and deletions back up to Google so both stay in step.
  Kind: feature.
  Source: in-session-2026-07-01.
  Scope refined (2026-07-02): spec docs/specs/2026-07-02-two-way-google-sync.md narrows v2.0 to edits + new contacts (push-create local-only, push-update locally-edited linked contacts) with automatic last-write-wins by Google updateTime timestamp. Deletions are NOT pushed in v2.0 (deferred; a locally-deleted linked contact stays on Google and reappears only on a full re-sync) — supersedes this bullet's original 'deletions' / deleteContact wording. Also folds in an honest 'last edited by you' timestamp (contact_edits table) surfaced on the contact list + footer last-synced. Spec passed /cold-eyes before implementation.
  Resolved (2026-07-02): two-way Google sync shipped as v2.0. Scope upgraded readonly->contacts (single-source SCOPES; legacy-token reconnect via token-file scope probe). sync_contacts is bidirectional (SyncResult): Step-0 snapshot of dirty-linked/local-only sets, pull defers dirty contacts (skip_google_ids), push-create for local-only (persists google_id+etag at once), push-update for edited linked contacts with fresh-etag + index-0 multi-value preservation, timestamp last-write-wins (RFC3339-parsed, tie->Google, absent updateTime->push_no_time+Google-wins), last_synced_at advances unconditionally. No deletions (v2.0). Plus honest edited_at (contact_edits table) surfaced on detail/list/footer. Spec docs/specs/2026-07-02-two-way-google-sync.md passed 4-loop /cold-eyes. 31 tests added; suite 276 green. DESIGN.md §4.4/§6.2/§8.2/§8.3/§9/§13 + README amended.

- ✅ [CL-0037] **Add tags/labels to contacts with filter-by-tag.**
  New tags table + contact_tags join table (many-to-many). UI: tag chips on the contact form and detail page; a tag filter on the contact list (reuse the existing list query filters). Highest-value 'steal' from Monica; fits the SQLite model cleanly with no new dependency.
  **Layman:** Group contacts under labels like 'family', 'work', or 'gym' and filter the list to just one group.
  Kind: feature.
  Source: in-session-2026-07-02 (steal-from-Monica).
  Resolved (2026-07-03): shipped as migration 008_tags.sql + tag model helpers + ?tag= AND filter + detail chips / list filter bar + merge tag-union. Spec docs/specs/2026-07-03-tags-labels-design.md (cold-eyes converged, 9 loops). 31 new tests, 328 suite total green.

- ✅ [CL-0038] **Add an 'upcoming birthdays' view.**
  Birthdays are already captured as a 'birthday' custom field (stored MM-DD or YYYY-MM-DD). Add a view/section that surfaces contacts whose birthday falls in the next N days, month-aware. No schema change needed; query the existing custom_fields rows.
  **Layman:** A little 'birthdays this week/month' list so you never miss one. The birthday data is already stored.
  Kind: feature.
  Source: in-session-2026-07-02 (steal-from-Monica).
  Resolved (2026-07-02): models.upcoming_birthdays() reads existing 'birthday' custom fields (MM-DD or YYYY-MM-DD), month-aware with Feb-29->Feb-28 fallback and age computation; new /contacts/birthdays route + birthdays.html + nav link. 15 tests added, no schema change.

- ✅ [CL-0039] **Add favourite/pinned contacts.**
  Add a boolean 'favourite' column to contacts (idempotent migration note: use a new table or a guarded migration since ADD COLUMN IF NOT EXISTS is unavailable in SQLite — see the CL-0026 pattern). Sort favourites first on the list; a star toggle on detail/list.
  **Layman:** Star the people you contact most so they pin to the top of the list.
  Kind: enhancement.
  Source: in-session-2026-07-02 (steal-from-Monica).
  Resolved (2026-07-03): shipped. Migration 007_favourites.sql (companion table, mirrors 005/006), models.set_favourite/is_favourite + an is_favourite EXISTS scalar pinning favourites first in list_contacts, a CSRF-guarded POST /contacts/<id>/favourite toggle, and star toggles on list rows (HTML5 form= attribute to avoid nesting inside #bulk-form) + the detail header. Spec ran /cold-eyes to convergence (4 loops; a real nested-<form> structural catch in loop 2). 21 new tests; ruff + mypy + 297 tests green.

- 💭 [CL-0040] **Add a per-contact interaction log ('last spoke on ...').**
  New interactions table (contact_id, date, note). Timeline on the contact detail page. NOTE: this nudges the app from 'contact manager' toward 'personal CRM' — kept as considered pending a decision on whether that scope creep is wanted.
  Survey 2026-12-22: Dex and Mesh sell keep-in-touch reminders as their
  main feature, so if this is taken up, include "remind me if I have not
  spoken to them for N weeks". Still a scope decision for the user.
  **Layman:** A simple running note of when you last talked to someone and what about.
  Kind: feature.
  Source: in-session-2026-07-02 (steal-from-Monica).

- 💭 [CL-0041] **Link relationships between contacts (spouse-of, works-with).**
  New contact_relationships table (from_id, to_id, kind). Show linked people on the detail page. NOTE: niche; kept as considered until the higher-value tag/birthday features prove the appetite.
  Survey 2026-12-22: Monica has relationships, and a request there to
  draw them as a graph has 39 thumbs-up (monicahq/monica #357, seen that
  day). Still a scope decision for the user.
  **Layman:** Connect two contacts so you can see family members or colleagues from a contact's page.
  Kind: feature.
  Source: in-session-2026-07-02 (steal-from-Monica).

- 💭 [CL-0042] **Make the web app phone-friendly (responsive + PWA).**
  Lightweight alternative to a native mobile app: responsive CSS for small screens + a web app manifest and a minimal service worker so Android/iOS can install it to the home screen. Kept as considered — only worth doing once the CRM-style features (CL-0037 tags, CL-0038 birthdays, CL-0040 interaction log) land and mobile access to them becomes valuable; the phone's native Contacts app + Google sync already covers plain contact data. No new backend dependency (manifest + JS only). CSP note: a service worker is same-origin so the existing default-src 'self' policy covers it.
  **Layman:** Make the existing website work nicely on a phone screen and let Android 'Add to Home Screen' so it opens like an app — no separate mobile app needed.
  Kind: feature.
  Source: in-session-2026-07-02.

- ✅ [CL-0043] **Show the list "Clear" button for a letter-only (and letter+tag) filter.**
  Pre-existing: the toolbar Clear guard in templates/contacts.html reads
  `{% if search or contact_type %}` — it omits `letter`, so a letter-only
  (alpha-nav) filter shows no Clear affordance. CL-0037 added `or active_tags`
  to it (tags need it) but deliberately left `letter` out to stay in lane. Fix:
  add `or letter` to that guard. The empty-state guard already includes `letter`,
  so the two guards are currently inconsistent. One-line template change + a route
  test asserting Clear shows for `?letter=A`.
  **Layman:** When you filter the contact list by just a starting letter, the "Clear" button is missing, so there's no one-click way back to the full list.
  Kind: fix.
  Source: in-session-2026-07-04 (pre-existing bug surfaced during CL-0037).
  Resolved (2026-07-04): added `or letter` to the toolbar Clear guard in templates/contacts.html:21, making it consistent with the empty-state guard (line 176). Regression test test_clear_button_shown_for_letter_only_filter added to tests/test_routes.py (TestLetterFilter). Full suite 329 passed.

- ✅ [CL-0045] **Fix Google Sync 500: photo helpers committed mid-savepoint, destroying it.**
  Pre-existing bug, explicitly flagged as out-of-scope "code-side
  question" in the two-way-sync spec (§5). models.set_contact_photo /
  clear_contact_photo called db.commit(); the sync pull invokes the first
  from inside the per-contact `SAVEPOINT person`, and a COMMIT destroys
  all SQLite savepoints, so the loop's `RELEASE SAVEPOINT person` threw
  `no such savepoint: person` -> /sync/start 500 on the happy path (any
  pulled contact with a downloadable photo). Fix: both photo helpers no
  longer commit (matching the "caller commits" convention of every other
  models helper); the manual upload route commits in _apply_photo, the
  sync path relies on its existing per-page commit. Regression test wraps
  _upsert_person in a SAVEPOINT and asserts RELEASE survives.
  **Layman:** Google Sync crashed with a "500" whenever a synced contact had a photo. Now it syncs cleanly.
  Kind: fix.
  Source: in-session-2026-07-05 (user-reported /sync/start 500).

- ✅ [CL-0046] **Add in-app Restart / Shutdown server controls on the Settings page.**
  Launched from a desktop icon (run.sh -> exec python app.py, no
  terminal, debug=False so no reloader), the user has no Ctrl-C. Restart
  = self re-exec (os.execv fresh python app.py); Shutdown = os._exit(0).
  Deferred on a daemon thread so the HTTP response flushes first; guarded
  against firing under pytest. POST /settings/server, CSRF-gated,
  localhost-only. Spec: docs/specs/2026-07-05-server-restart-control.md
  (spec passed /cold-eyes, 5 loops).
  **Layman:** Buttons on the Settings page to restart or stop the server, so you don't need a terminal when you launch from the desktop icon.
  Kind: feature.
  Source: user-request-2026-07-05.
  Resolved (2026-07-05): Settings page has Restart + Shutdown buttons. Restart respawns a fresh detached python app.py via subprocess.Popen (close_fds drops the inherited Werkzeug socket) then os._exit(0) — in-place os.execv was tried and failed (Werkzeug marks its listen socket inheritable, serving.py:1105, so it survives execve and blocks rebind); found by a real port-5099 smoke test. Deferred on a daemon thread (guarded under pytest), CSRF-gated, localhost-only, data-confirm modal. 355 tests green + end-to-end smoke test.

- ✅ [CL-0047] **Page construction standard: one consistent look across all pages, tabs on Settings.**
  Establishes a documented page-construction standard (page_header
  macro, card sections, .form-group/.form-actions forms, button
  placement, tabs) and migrates every page to it — the contact edit form
  gains the Settings card look; Settings sections become tabs. Spec:
  docs/specs/2026-07-05-page-construction-standard.md (spec passed /cold-eyes, 6 loops).
  **Layman:** Make every page look and feel like the Settings page, and put the Settings sections into tabs.
  Kind: refactor.
  Source: user-request-2026-07-05.
  Resolved (2026-07-05): page_header macro (_macros.html), base fieldset now renders as a card (matches Settings), .form-group forms + .form-actions, .card-title, .page-header, and progressive-enhancement tabs (app.js separate IIFE, tab-bar hidden until .js-tabs, type=button, roving tabindex, Save hidden on Server tab). Settings sections are tabs; contact form + all pages migrated; contact_detail keeps its .detail-header variant. Spec passed 6-loop /cold-eyes. 356 tests green (+1), all templates compile + render 200, app.js valid, CSS balanced. DESIGN.md §10.1 records the standard. Manual visual QA pending (no browser automation here).

- ✅ [CL-0048] **app.js single-IIFE early return strands back-to-top / --header-h on most pages.**
  static/app.js is one big IIFE (lines 2-534). The custom-fields
  block does `if (!container || !addBtn) return;` at line 347, which
  returns from the WHOLE IIFE. So on any page without #custom-fields
  (Settings, contact list, detail, sync, import, merge, duplicates,
  birthdays) everything after line 347 never runs — including the
  back-to-top button wiring and the --header-h sticky-header height calc
  the list page's sticky filter bar relies on. Fix: split app.js into
  independent per-feature IIFEs (or replace the early return with a guarded
  block) so one absent element can't disable later features. Found while
  restructuring app.js for CL-0047 settings tabs.
  **Layman:** The 'back to top' button and the sticky filter-bar positioning silently don't work on most pages (everywhere except the contact add/edit form).
  Kind: fix.
  Source: surfaced-during-CL-0047 cold-eyes 2026-07-05.
  Resolved (2026-09-07): the sticky-header height calc and the
  back-to-top wiring now live in their own IIFE, alongside the tabs
  block that was already separated for the same reason. Verified: the
  file parses under `node --check`, and the moved code sits outside the
  IIFE carrying the custom-fields early return. Found again independently
  by two lanes of a full review sweep, which also established the exact
  extent — `--header-h` is set only on the contact form and consumed only
  on the contact list, so the measurement never reached the page that
  needed it and the sticky bar always used its hardcoded fallback.
  Two defects in the moved lines were fixed with it: the deprecated
  `pageYOffset` alias, and a smooth scroll that ignored
  `prefers-reduced-motion` despite DESIGN.md §10 promising support.

- ✅ [CL-0049] **Standalone one-file launchers per OS (AppImage / .exe / .dmg) via PyInstaller + GitHub Actions.**
  Design: docs/specs/2026-07-10-standalone-launchers-design.md. Freeze the Flask app with PyInstaller into one self-contained artefact per OS; GitHub Actions runners build all three (Linux/Windows/macOS can't cross-build), with local pre-flight builds on Linux (native) and Windows (Wine). Key code changes: frozen-aware data dir (~/.config/contact-list), resource_path helper for bundled templates/static/migrations, and --google-auth self-dispatch so OAuth works in the frozen binary. macOS ad-hoc-signed arm64 .dmg (unsigned/no-notarization out of scope). Cutting v1.0.0 is a separate follow-on.
  **Layman:** A single download-and-run file for Linux, Windows, and Mac so anyone can use the app without installing Python or any dependencies.
  Kind: package.
  Source: user-request-2026-07-10.
  Design spec signed off 2026-07-10 after /cold-eyes converged (6 loops, 2 cold reviewers/loop; polish-only at loop 6, zero CRITICAL/HIGH). Spec: docs/specs/2026-07-10-standalone-launchers-design.md. Pending user review before the implementation plan.
  Resolved (2026-07-10): standalone launchers implemented across 10 TDD tasks + a whole-branch review, all on main. Code: resources.py (resource_path), frozen DB path (config.py), _auth_command dispatch (routes/sync.py), launcher.py entrypoint, favicon PNG. Packaging: contact-list.spec, make-icons.sh, build-linux.sh (AppImage; pre-fetches the AppImage runtime via curl + --runtime-file to dodge appimagetool's hanging downloader), build-windows.sh + wine-setup.sh (Wine pre-flight), build-macos.sh (CI-only). CI: .github/workflows/release.yml — dry-run built Linux+Windows+macOS all green on real runners (Linux needed desktop-file-utils). Verified: AppImage + Wine .exe launch and serve; frozen data lands in ~/.config/contact-list; frozen Google auth completes end-to-end. 364 tests green, ruff+mypy clean. Follow-on (separate): tag/publish the first release + reconcile CL-0050.

- ✅ [CL-0050] **CHANGELOG [1.0.0] says "Initial public release" but was never tagged/published.**
  Found during CL-0049 cold-eyes. CHANGELOG.md:166-169 has a dated [1.0.0] - 2026-06-30 section labelled "Initial public release", but there is no git tag, GitHub Release, or binary. Reconcile as part of the release follow-on (tagging): either the current [Unreleased] items fold into the real 1.0.0 first publish, or 1.0.0 is retroactively marked and the new work ships as 1.1.0.
  **Layman:** The release notes claim version 1.0.0 was released, but it never actually was (no download exists). Reword when we cut the real first release.
  Kind: doc-fix.
  Source: cold-eyes-2026-07-10 (CL-0049 spec review).
  Resolved (2026-07-12): folded [Unreleased] + the never-published [1.0.0] foundation into one [1.0.0] - 2026-07-12, tagged v1.0.0, and pushed. GitHub Actions built and published the first release with all three self-contained binaries (AppImage / .exe / .dmg). Added APP_VERSION to config.py (shown in footer) + packaging/check-version-drift.sh + .claude/bump.json recipe.

- ✅ [CL-0052] **System-tray icon with right-click Open / Restart / Quit menu (cross-platform).**
  Add a system-tray/menu-bar icon (via pystray) with a right-click menu: Open Contact List, Restart, Quit. Tray owns the main thread; the web server moves to a stoppable background-thread handle. Graceful fallback to today's headless behaviour where no tray is available. Scope: frozen app AND from-source (run.sh routes through launcher.py). Raises DESIGN.md §3 dep budget to 8 (pystray, justified like Pillow). Design: docs/specs/2026-07-12-system-tray-icon.md. Linux tray backend + AppImage bundling being grounded by a deep-research pass first (highest-risk area). Must pass /cold-eyes before implementation.
  **Layman:** A little icon by the clock so you can open, restart, or quit the app without hunting for its window — on Windows, macOS, and Linux.
  Kind: feature.
  Source: user-request-2026-07-12.
  Progress (2026-07-12): deep-research pass complete (run wf_0fe49d44-bb6, 24 confirmed claims / 21 sources); §4/§6 finalised — Linux backend = pystray appindicator (SNI over DBus; xorg rejected, no menu), AppImage bundling via PyInstaller 6.3.0+ built-in GI hooks. Spec cold-eyes converged after 7 cold loops to polish-only (verdict "implementable as-is"); Status → REVIEWED. Awaiting user sign-off before writing-plans / implementation.
  Shipped in v1.1.0 (2026-07-12). Cross-platform system-tray icon (Open/Restart/Quit) via pystray; server moved to a stoppable background thread, tray owns the main thread; graceful headless fallback. Verified on KDE Wayland (tray icon + menu + Quit work). Two verification-found bugs fixed en route: frozen browser-open LD_LIBRARY_PATH leak (browser.py open_url), and the missing DBus GI typelib (hiddenimports). Reviewed per-task + final whole-branch (Ready to merge).

- ✅ [CL-0056] **PORT and LWSM_MANAGED env vars for an external process manager.**
  config.resolve_port() resolves PORT -> CONTACT_LIST_PORT -> 5002 and is
  called at both bind sites (launcher.py, app.py __main__), so the value
  reaching make_server/app.run is the derived one. PORT must be an integer
  in [1024, 65535]; an invalid value exits non-zero naming the value rather
  than falling back silently. CONTACT_LIST_PORT keeps its behaviour and its
  (absent) range, and no longer raises at import on a non-integer. Every
  binding path prints "Listening on http://127.0.0.1:<port>" to stdout (a
  print, not a log — the frozen path logs to a file). INV-4's
  single-instance hand-off is split: PORT-supplied + busy exits non-zero
  with no browser; PORT absent is unchanged. LWSM_MANAGED=1 skips the tray
  only (branch taken before the tray try/except so the fallback log stays
  truthful); it gates nothing else.
  **Layman:** An external tool can now tell the app which port to use and ask it to run without its taskbar icon, without anyone editing the code.
  Kind: feature.
  Source: user-request-2026-08-06.

- ✅ [CL-0299] **Hold several phones and emails per contact, each with a label.**
  A contact has one email and one phone column, and a merge puts extras in
  custom fields such as "Phone 2". Google, vCard, Apple, Nextcloud and khard
  hold labelled lists. Needs a spec: it changes the data model, search,
  duplicate matching, import, export, merge and sync (spec §6 preserves but
  hides the extras). It would also make the README claim in CL-0270 true.
  Seen in: khard, Nextcloud Contacts, Apple Contacts.
  Spec: docs/specs/CL-0299-several-phones-emails.md, drafted 2026-12-24,
  not reviewed and not built. Waiting-on: user (should a number removed
  at Google also go here?, 2026-12-24). Does not block building.
  Recommended: yes, as happens to the one number today.
  Spec reviewed 2026-12-24 (one loop, 15 found and fixed) and accepted.
  Building.
  Built and reviewed 2026-12-24 (two cold lanes; the serious findings
  are fixed, the small ones are their own items). Not tried on a real
  Google account. Waiting-on: user (should a number removed at Google
  also go here?, 2026-12-24). Recommended: yes, as built.
  **Layman:** Store a mobile, work and home number for one person, not just one number.
  Kind: feature.
  Source: user-request-2026-12-22 (similar-product survey).

- ✅ [CL-0300] **Keep deleted contacts in a trash for 30 days, with Restore.**
  Delete, bulk delete and merge are permanent today. Keep the contact, its
  fields, tags and photo for 30 days, with Restore and Empty trash. Needs a
  spec: a trashed contact must stay out of lists, search, duplicates, exports
  and sync, and restoring one still on Google must not create a second copy.
  Seen in: Google Contacts (30 days). Requested: nextcloud/contacts #296.
  Spec: docs/specs/CL-0300-trash.md, accepted 2026-12-23, not built.
  Waiting-on: user (when a contact deleted on Google is restored here, should
  it go back to Google too?, 2026-12-23). Does not block building.
  Recommended: yes, so both address books stay the same.
  Built 2026-12-24. The question above stays open; built as recommended.
  **Layman:** A contact deleted by mistake can be brought back.
  Kind: feature.
  Source: user-request-2026-12-22 (similar-product survey).

- 🚧 [CL-0301] **Back up the contacts and photos automatically, and restore from the app.**
  Everything lives in one database and a photo folder on one computer. Once a
  day at start, write a dated copy with sqlite3's backup API plus the photos,
  keep the last few, and offer Back up now and Restore on Settings. Leave
  credentials and the Google token out of the copy. README backup wording is
  CL-0271. Seen in: Apple Contacts and Fossify Contacts (manual backups).
  Spec: docs/specs/CL-0301-backup-and-restore.md, accepted 2026-12-23.
  In progress.
  Waiting-on: user (after a restore, who wins when Google has a newer copy of
  a contact, and should copies also go to a USB stick or cloud folder?,
  2026-12-23). Neither blocks building. Recommended: Google wins, as in every
  sync; and no second place for now.
  Built 2026-12-23. Still open: try backup and restore by hand in the
  packaged app (spec section 7), and a cold review of the code.
  **Layman:** Your contacts are copied to a safe file regularly, and one click brings them back.
  Kind: feature.
  Source: user-request-2026-12-22 (own suggestion).

- ✅ [CL-0302] **Export and import tags.**
  The README says tags are not exported, so an export and re-import loses
  them. vCard has a standard CATEGORIES property for this; CSV can carry one
  Tags column. Import adds tags within the existing caps.
  **Layman:** Moving your contacts to another computer keeps their tags.
  Kind: enhancement.
  Source: user-request-2026-12-22 (own suggestion).

- ✅ [CL-0303] **Act on many ticked contacts at once: tag, untag, star, export.**
  The bulk bar only offers Delete. Reuse its selection and server-side cap for
  add tag, remove tag, favourite and export selected.
  Seen in: Nextcloud Contacts and Google Contacts (labels).
  **Layman:** Tick several contacts and tag them all in one go.
  Kind: enhancement.
  Source: user-request-2026-12-22 (similar-product survey).

- ✅ [CL-0304] **Export one contact, or the filtered list, as a vCard.**
  Export always covers the whole database. Add Download vCard on the contact
  page, and let the list export follow the current search and tag filter.
  Seen in: Apple Contacts. Requested: nextcloud/contacts #111.
  **Layman:** Send one person's details to someone without exporting everybody.
  Kind: enhancement.
  Source: user-request-2026-12-22 (similar-product survey).

- 📋 [CL-0305] **Show a contact as a QR code to scan with a phone.**
  Encode a short vCard (no photo or notes) as an inline image made locally;
  never call an online QR service. The runtime dependency budget is full
  (DESIGN §3), so decide between a small vendored encoder and an exception.
  Seen in: KAddressBook.
  Waiting-on: user (vendor a small QR encoder, or allow a dependency?,
  2026-12-23). Recommended: vendor one small MIT-licensed encoder file, since the
  dependency budget is full.
  **Layman:** Point your phone at the screen to save a contact on it.
  Kind: feature.
  Source: user-request-2026-12-22 (similar-product survey).

- ✅ [CL-0306] **Offer birthdays as a calendar file.**
  Export the birthday fields as a standard .ics file of yearly all-day events.
  A calendar app on the same computer could also subscribe to the address;
  online calendars cannot reach it, as the app answers only locally.
  Seen in: Apple Contacts, Nextcloud Contacts, KAddressBook.
  **Layman:** Birthdays show up in your normal calendar app.
  Kind: feature.
  Source: user-request-2026-12-22 (similar-product survey).

- 🚧 [CL-0307] **Remind me of birthdays and other dates.**
  The Birthdays page only helps if it is opened. Show a tray notification,
  with a setting for how many days ahead, and cover other yearly dates such
  as anniversaries. Check first which desktops pystray can notify on.
  Seen in: Monica, Google Contacts.
  Built 2026-12-23: one notification each time the tray icon starts, with a
  setting for how many days ahead. Not seen as a real desktop notification.
  Still open: a computer left on for days gets no new message, and other
  yearly dates have no field of their own.
  Waiting-on: user (may the app also check once a day while it runs, and
  do you want anniversaries?, 2026-12-23). Recommended: yes to the daily
  check, which needs an exception to DESIGN 7.2; anniversaries only if you
  would use them.
  **Layman:** The app tells you when a birthday is near, so you need not open the page to check.
  Kind: feature.
  Source: user-request-2026-12-22 (similar-product survey).

- ✅ [CL-0308] **Open an address on a map.**
  Link the address field to a map search. Load nothing until it is clicked:
  the click sends that address to the map site, so say so beside the link.
  Seen in: Apple Contacts.
  **Layman:** Click an address to see where it is.
  Kind: enhancement.
  Source: user-request-2026-12-22 (similar-product survey).

- ✅ [CL-0309] **Copy the email addresses of the ticked contacts.**
  Put the ticked contacts' addresses on the clipboard as one list, and say how
  many had none. A mailto link would break on a long list.
  Seen in: Apple Contacts (email a list), Fossify Contacts (groups).
  **Layman:** Email a whole group by pasting their addresses into your mail program.
  Kind: enhancement.
  Source: user-request-2026-12-22 (similar-product survey).

- 💭 [CL-0310] **Save a search and tag filter under a name.**
  Store the list page's current query under a name and list it by the tag bar.
  Considered: tags already cover much of this.
  Seen in: Apple Contacts (Smart Lists), KAddressBook.
  **Layman:** Keep a filter you use often one click away.
  Kind: feature.
  Source: user-request-2026-12-22 (similar-product survey).

- 💭 [CL-0311] **Print the contact list or address labels.**
  A print stylesheet for the list is cheap; label sheets need page sizes and
  one structured address per contact. Considered until someone needs it.
  Seen in: Apple Contacts, KAddressBook.
  **Layman:** Make a paper phone list or sticky labels for envelopes.
  Kind: feature.
  Source: user-request-2026-12-22 (similar-product survey).

- 💭 [CL-0312] **Let phones and mail apps sync directly, through a CardDAV server.**
  It needs the app to
  listen beyond this computer, with a login and encryption, which reverses its
  localhost-only rule. Exporting to an existing server such as Radicale may be
  the smaller route. Considered: the user's decision.
  Seen in: Nextcloud, Radicale, Baikal. Requested: monicahq/monica #42.
  **Layman:** Your phone could sync with this app without going through Google.
  Kind: feature.
  Source: user-request-2026-12-22 (similar-product survey).

- 💭 [CL-0313] **Match tags with Google Contacts labels.**
  Google calls these contact groups, with their own API calls and quota. Needs
  a spec for renames, deletes and Google's built-in groups. Considered until
  the batched push (CL-0221) has run against a real account.
  **Layman:** Tags you set here would also appear in Google Contacts, and the other way round.
  Kind: feature.
  Source: user-request-2026-12-22 (own suggestion).

- ✅ [CL-0314] **A lost reply from Google can make the next sync create the same contacts twice.**
  If Google creates contacts but its reply never arrives, they stay unlinked
  here and are created again by the next sync.
  Google offers no repeat-safe key. The gap is older than CL-0221, but one
  lost reply now covers up to 200 contacts, not one. Fix idea: after such a
  failure, have the next pull link a new Google contact to an unlinked local
  one with the same name, email and phone. Found while building CL-0221.
  Fixed 2026-12-23: contacts are noted before they are sent, and the next
  pull links Google's copy. Not seen on a real account: whether Google lists
  the name, email and phone exactly as sent. If it rewords them, the
  duplicate returns.
  **Layman:** If the connection drops at the wrong moment, some contacts could appear twice in Google.
  Kind: fix.
  Source: in-session-2026-12-22 (CL-0221).

- 📋 [CL-0315] **A first sync downloads contact photos one at a time.**
  Measured with a counting fake: 1000 contacts with photos make 1000 downloads,
  one after another. Later syncs skip unchanged photos (CL-0088). Google has no
  batch call for photos, so the fix is a few downloads at once, keeping the
  database writes and the CL-0294 checks on one thread. Split from CL-0221.
  Waiting-on: user (may a sync use four short-lived download threads?,
  2026-12-23). DESIGN 7.2 forbids threads for app work. Recommended: no, and
  drop this item: it saves a minute or two, once, on a first sync.
  **Layman:** The first sync of many contacts with photos could finish sooner.
  Kind: perf.
  Source: in-session-2026-12-22 (CL-0221).

- ✅ [CL-0318] **Edits to a contact already on Google are never sent.**
  The push read Google's copy without asking for `metadata`, so it had no edit
  time and held every edit back. Seen on 2026-12-23: two edits from
  2026-07-05 were still pending after a real sync. The update also left out
  `metadata.sources`, which Google's API description says is refused with a
  400. Both are fixed. The test fake hid the first by returning `metadata`
  unasked; it now follows both rules. In progress until a real sync sends the
  two edits. Spec: docs/specs/2026-07-02-two-way-google-sync.md section 5.
  Resolved (2026-12-23): a real sync reported "2 updated" and both edits left
  sync_pending.
  **Layman:** Changes you made here to a contact that is also on Google never reached Google.
  Kind: fix.
  Source: user-report-2026-12-23.

- ✅ [CL-0319] **The sync report vanishes before it can be read.**
  Messages fade after 6 seconds. Those on the Google Sync page now stay until
  closed (keep_messages in templates/base.html).
  **Layman:** The message after a Google sync now stays until you close it.
  Kind: fix.
  Source: user-report-2026-12-23.

- 🚧 [CL-0320] **Contacts deleted on Google may not be deleted here.**
  The pull reads `metadata.deleted` but does not list `metadata` in
  _PULL_FIELDS; Google's own sync sample does. Not confirmed. Check with a
  throwaway contact deleted on Google. Changing the pull's fields needs a new
  sync token, because Google requires the same parameters as the call that
  issued it. Found while fixing CL-0318.
  Confirmed 2026-12-23 with a contact added here and deleted on Google:
  over an hour later Google's list of changes still left it out, with or
  without metadata, while a read by name gave 404. Fixed: a linked
  contact the pull should have listed is read by name, and a 404 deletes
  it here. In progress until a real sync deletes it. Spec:
  docs/specs/2026-07-02-two-way-google-sync.md section 5.
  Seen 2026-12-23: a real sync reported "436 imported from Google, 1
  deleted here", removed only the test contact and changed no other.
  Still to see: a contact Google has already listed, deleted there and
  then dropped by a list of changes.
  Waiting-on: user (add "Zztest Second" at Google, sync, delete it there,
  sync: was it deleted here?, 2026-12-23).
  **Layman:** If you delete a contact in Google, this app might keep it.
  Kind: investigate.
  Source: user-report-2026-12-23.

- ✅ [CL-0321] **Error and warning messages on other pages fade after 6 seconds.**
  CL-0319 fixed the Google Sync page only. An error or a warning, such as the
  duplicate-name note, still fades on every other page (static/app.js). Fix:
  fade success messages only.
  Resolved (2026-12-23): base.html marks every message except a success one to
  stay until closed. Two test cases failed before the fix and pass after it.
  **Layman:** Problem messages can disappear before you finish reading them.
  Kind: accessibility.
  Source: user-report-2026-12-23.

- ✅ [CL-0322] **An edit saved while a sync runs is lost if Google lists that contact as deleted.**
  The pull treats a listed deletion as unedited unless the edit was in the
  snapshot taken when the sync began (_upsert_person, google_sync.py). The
  CL-0320 check by name already looks again just before it deletes. Fix: do the
  same for a listed deletion, and unlink the contact instead.
  Priority: 3 — needs an edit within seconds of a sync, but loses it silently
  Fixed 2026-12-23: each page of the pull looks again for edits, and defers or
  unlinks such a contact. A listed change overwrote the edit too; same fix.
  **Layman:** If you edit a contact during a sync that is deleting it, your edit could vanish with it.
  Kind: fix.
  Source: review-lane-2026-12-23.

- ✅ [CL-0323] **A contact Google gives a new name could be added twice, and the old copy deleted.**
  Google can change a contact's resourceName. The pull matches on that name only,
  so the renamed contact is added as new. After a full list the old one is read by
  name, and a 404 would delete it with its tags and favourite mark. A name in
  previousResourceNames is already spared (CL-0320). Check whether Google fills
  that in on a full list, and whether the old name still resolves; then relink.
  Priority: 3 — could lose tags and favourites, but not seen on a real account
  Fixed 2026-12-23. Google's API description says it gives old names only in a
  list of changes, and answers a read by an old name with the new one. The row is
  relinked either way. Not seen on a real account. Spec:
  docs/specs/2026-07-02-two-way-google-sync.md section 5.
  **Layman:** If Google changes its internal ID for a contact, its tags and star here could be lost.
  Kind: investigate.
  Source: review-lane-2026-12-23.

- 💭 [CL-0324] **A REST JSON API.**
  DESIGN's old version table listed it as v2.2; the table is gone (CL-0279).
  Nothing needs it today, and the app answers only this computer.
  Waiting-on: user (keep this idea or drop it?, 2026-12-23). Recommended: drop.
  **Layman:** Other programs could read and change your contacts through this app.
  Kind: feature.
  Source: design-doc-2026-03-30 (version plan, v2.2).

- ✅ [CL-0325] **A push can send commits made while its checks were running.**
  Git reads the branch again after the pre-push hook ends. Commits landed on
  main during the 2026-12-23 run went out with it (aeeab89, where the checks
  had started on 9d2d817). The hook now refuses when a pushed branch moved.
  **Layman:** Code could reach GitHub without the checks having run on it.
  Kind: fix.
  Source: in-session-2026-12-23.

## Audit & Review Follow-ups

Items deferred from `/audit` and `/indie-review` sweeps that are not fixed inline.

- ✅ [CL-0008] **Add schema-version tracking and make migrations upgrade-safe.**
  init_db re-runs every .sql file each start (idempotent only because of IF NOT EXISTS); there is no version tracking, so a non-idempotent future migration can't run. Also migration 002's UNIQUE INDEX on custom_fields aborts startup on any pre-existing DB that already holds case-variant duplicate field names. Add a schema_version table and guard/clean before the unique index. No current bug on fresh installs.
  **Layman:** Make future database upgrades safe and repeatable.
  Kind: refactor.
  Source: indie-review-2026-06-30 data-layer.
  Resolved (2026-07-01): schema_version table tracks applied migrations (each runs once); migration 002 dedups case-variant custom-field names before its UNIQUE INDEX.

- ✅ [CL-0009] **Detect an expired Google sync token via HttpError status, not a message substring.**
  google_sync.sync_contacts currently matches 'sync token' in the error text (case-insensitive). Match on googleapiclient.errors.HttpError status 400 + the EXPIRED_SYNC_TOKEN reason so a wording change in Google's message can't break self-healing.
  **Layman:** Make the Google re-sync recovery more reliable.
  Kind: enhancement.
  Source: indie-review-2026-06-30 google-sync.
  Resolved (2026-07-01): expired sync token detected via HttpError 400 + EXPIRED_SYNC_TOKEN reason (_is_expired_sync_token), not a message substring.

- ✅ [CL-0010] **Improve company-vs-individual detection in Google import.**
  _upsert_person flags 'company' only when the organization name exactly equals the display name, so most company contacts import as 'individual'. Use a better signal (presence of an organization with no personal name, contact group membership, etc.).
  **Layman:** Better guess whether an imported Google contact is a person or a company.
  Kind: enhancement.
  Source: indie-review-2026-06-30 google-sync.
  Resolved (2026-07-01): a Google contact with an organization but no given/family name classifies as company.

- ✅ [CL-0011] **Harden the credentials directory permissions to 0700.**
  The token file is created 0600, but ~/.config/contact-list is created with the default umask (often 0755), leaving it traversable by other local users. Create/chmod the dir 0700. Token bytes are already protected; this is defence-in-depth.
  **Layman:** Lock down the folder that holds your Google login token.
  Kind: security.
  Source: indie-review-2026-06-30 google-sync.
  Resolved (2026-07-01): config.ensure_private_dir() makedirs+chmod 0700 at all three creation points.

- ✅ [CL-0012] **Tighten the CSP by removing style-src 'unsafe-inline'.**
  Current CSP (matching DESIGN) allows inline style attributes. Move the handful of inline style= attributes (base.html, contacts.html, duplicates.html) into the stylesheet, then drop 'unsafe-inline' from style-src.
  **Layman:** Make the page's security policy a little stricter.
  Kind: security.
  Source: indie-review-2026-06-30 routes.
  Resolved (2026-07-01): inline style= moved to CSS utility classes; style-src 'unsafe-inline' dropped from the CSP; DESIGN.md §6.3 updated.

- ✅ [CL-0013] **Normalize phone numbers in duplicate detection.**
  find_duplicates matches phone with exact string equality, so '+1 555-1234' and '5551234' aren't flagged as the same. Compare on a normalized (E.164) form. Mitigated today because input is normalized via format_phone, but imported/legacy data can differ.
  **Layman:** Catch duplicate contacts even when the same number is typed differently.
  Kind: enhancement.
  Source: indie-review-2026-06-30 data-layer.
  Resolved (2026-07-01): find_duplicates compares phones on normalized E.164 (phoneutil.normalize_e164), region from settings, exact-match fallback.

- ✅ [CL-0014] **Fold accented initials onto their base letter in the alpha nav.**
  Non-ASCII initials are now consistently bucketed under '#' (count and filter agree). A nicer UX would fold 'É'->'E' (unicodedata) so accented-initial names appear under their base letter. Requires consistent folding in both get_letter_counts and the letter filter.
  **Layman:** Show names like 'Élodie' under 'E' instead of the '#' bucket.
  Kind: enhancement.
  Source: indie-review-2026-06-30 data-layer.
  Resolved (2026-07-01): first_letter() SQLite function folds accented initials to the base letter, used by both the counts and the letter filter.

- ✅ [CL-0015] **Add a data-layer contact_type guard (defense-in-depth).**
  create_contact relies on the SQL CHECK(type IN ('individual','company')) constraint; the route validates too. Add an explicit guard in the data layer for a clean error instead of a raw IntegrityError 500, mirroring the field_name validation now in place.
  **Layman:** Extra safety check so an invalid contact type fails cleanly.
  Kind: enhancement.
  Source: indie-review-2026-06-30 data-layer.
  Resolved (2026-07-01): create/update_contact raise ValueError on a bad contact_type instead of a raw IntegrityError 500.

- ✅ [CL-0019] **Make Google-sync per-record isolation robust on Python 3.10/3.11.**
  The per-contact SAVEPOINT/ROLLBACK isolation in google_sync.sync_contacts is verified correct on Python 3.12+ (this system runs 3.13). On legacy sqlite3 (Python <=3.11, isolation_level='') a SAVEPOINT issued in autocommit can make ROLLBACK TO SAVEPOINT a no-op, silently weakening the isolation. DESIGN.md targets Python 3.10+. Either require 3.12+ (note in DESIGN/requirements) or add an explicit BEGIN / sys.version_info guard.
  **Layman:** Make sure the import safety net works on older Python versions too.
  Kind: fix.
  Source: indie-review-2026-06-30 loop3.
  Resolved (2026-07-01): documented Python 3.12+ requirement for the SAVEPOINT isolation (DESIGN.md §3 + requirements.txt) and flagged it at the SAVEPOINT.

- ✅ [CL-0020] **Make a mid-pagination Google-sync error preserve already-imported pages.**
  A non-token exception from people().list() mid-pagination returns (0, error) and the whole transaction rolls back, discarding successfully-imported earlier pages and reporting 0 synced. Since import is idempotent on google_id, commit completed pages (or persist a resume cursor) so a transient API hiccup on page 2 doesn't throw away page 1.
  **Layman:** If a sync fails halfway, keep the contacts already imported instead of discarding them.
  Kind: enhancement.
  Source: indie-review-2026-06-30 loop3.
  Resolved (2026-07-01): sync commits each page and returns the count synced so far, so a mid-pagination error keeps earlier imports (guarded reset).

- ✅ [CL-0021] **Bind the dev server to 127.0.0.1 literally instead of 'localhost'.**
  app.py uses app.run(host='localhost'); DESIGN.md §6.3 specifies 127.0.0.1. 'localhost' can resolve to ::1 or, under an unusual /etc/hosts, a broader interface. Use the literal 127.0.0.1 to match the contract. Only affects the built-in dev server, not a gunicorn/uwsgi deployment.
  **Layman:** Tiny networking nitpick so the app matches its stated localhost-only rule exactly.
  Kind: security.
  Source: indie-review-2026-06-30 loop3.
  Resolved (2026-07-01): dev server binds literal 127.0.0.1 instead of 'localhost'.

- ✅ [CL-0027] **Normalize phone numbers on the duplicates scan page.**
  find_all_duplicates() groups phones by exact string match, while find_duplicates() normalizes to E.164 (CL-0013). So the scan page and the on-create warning disagree. Group by phoneutil.normalize_e164(phone, region) so both use the same comparison.
  **Layman:** The duplicates page misses phone numbers that are the same but typed differently — make it catch them like the add-contact warning already does.
  Kind: fix.
  Source: in-session-2026-07-01.
  Resolved (2026-07-01): find_all_duplicates now buckets phones by phoneutil.normalize_e164(phone, region); route passes g.settings['phone_region']. New test test_duplicate_phones_normalized. Scan page now agrees with the on-create warning.

- ✅ [CL-0028] **Set SESSION_COOKIE_SAMESITE = 'Lax'.**
  Not set in config.py (Flask defaults it to None). Defense-in-depth under the existing CSRF token; no downside on a same-origin localhost app. One line in Config.
  **Layman:** Add a second, browser-enforced guard against cross-site form submissions.
  Kind: security.
  Source: in-session-2026-07-01.
  Resolved (2026-07-01): Config.SESSION_COOKIE_SAMESITE = 'Lax'. Verified SameSite=Lax on the session Set-Cookie.

- ✅ [CL-0029] **Add a GitHub Actions CI workflow.**
  No .github/workflows/ exists. Add a workflow running ruff + mypy + pytest on Python 3.12 and 3.13. Public repo -> free Linux runner minutes; guards the 123-test suite on every push.
  **Layman:** Automatically run the tests and checks every time code is pushed.
  Kind: chore.
  Source: in-session-2026-07-01.
  Resolved (2026-07-01): added .github/workflows/ci.yml — ruff + mypy + pytest matrix on Python 3.12 and 3.13, runs on push and PR to main. Least-privilege permissions (contents: read), pip cache, actions/checkout@v7 + setup-python@v6.

- ✅ [CL-0030] **Add a pyproject.toml for tool configuration.**
  Tool config (ruff line-length 100, mypy strictness, pytest paths) is implicit/local-cache-only today. Codify it so CI and local runs share identical settings.
  **Layman:** Put the code-style and test settings in one file so they're the same everywhere.
  Kind: chore.
  Source: in-session-2026-07-01.
  Resolved (2026-07-01): added pyproject.toml centralising ruff (line-length 100, target py312), mypy (py312, scoped stub-ignores for the untyped Google client libs), and pytest (testpaths=tests) config. Verified ruff/mypy/pytest all read config from the file and pass (124 tests green). One latent type bug fixed en route: models.create_contact narrows cursor.lastrowid (int|None) with an assert.

- ✅ [CL-0044] **Re-baseline or retire DESIGN.md §14 "Total pip install < 20 MB" budget row.**
  DESIGN.md §14's `Total pip install | < 20 MB` row is stale by ~15x: the
  current venv site-packages is ~296 MB (googleapiclient ~100 MB, phonenumbers
  ~46 MB, plus grpc/others), independent of CL-0035. CL-0035 adds Pillow 12.3.0 (~21 MB:
  PIL 7 MB + pillow.libs 14 MB). The row reads as a live gate but is
  aspirational only. Either raise it to a realistic figure (or split "wheel size"
  vs "installed size"), or drop the row and keep only the meaningful shipped-`.py`
  soft target. Pre-existing; not introduced by CL-0035.
  **Layman:** One line in the design doc says the installed code should be under 20 MB, but it's already about 296 MB — the line is long out of date and misleading.
  Kind: doc-fix.
  Source: in-session-2026-07-04 (surfaced during CL-0035 cold-eyes).
  Resolved (2026-09-07): took both options the bullet offered, split by
  row. Measuring first showed the problem was wider than the bullet knew
  — EVERY row was breached, not just the pip one, including the row
  already labelled a soft target.

  Re-baselined the four source rows against measured figures, dated, with
  the commands that reproduce them, so the next reader re-derives instead
  of trusting. Dropped the other two: an empty SQLite database measures
  nothing meaningful and never said whether it meant before or after
  migrations, and no size figure could have been a control for the pip
  install, because the budget that actually governs is §3's eight-package
  direct limit. Stating it twice gave two answers that could disagree.

  Also stated outright that nothing checks any of these — no test asserts
  one and no CI step reads the table — because reading as a live gate
  while universally breached is what made the row misleading rather than
  merely wrong.

  CLAUDE.md rule 14: applied the test. Correcting stale counts is the
  exemption's own named case. Dropping the two rows is closer to the
  line, so under the grey-zone rule it is recorded here rather than
  gated: a wrong no is self-correcting on this document's next real gate,
  and neither row instructed anyone to do anything a reader now does
  differently.

- ✅ [CL-0051] **Bump actions/upload-artifact and actions/download-artifact v4 → v5 in release.yml (Node 20 deprecation).**
  The v1.0.0 release run surfaced deprecation annotations: actions/upload-artifact@v4 (build-linux/windows/macos) and actions/download-artifact@v4 + softprops/action-gh-release@v2 (release job) target Node.js 20, force-run on Node 24 for now. Per DESIGN.md deps-latest policy, bump upload-artifact and download-artifact to @v5; re-check action-gh-release for a newer major. checkout@v7 / setup-python@v6 are already current.
  **Layman:** The release build works but GitHub warned that two of its helper steps use an old, soon-to-be-removed engine. Updating them now avoids a hard failure later.
  Kind: chore.
  Source: in-session-2026-07-12 (v1.0.0 release run annotations).
  Resolved (2026-07-12): bumped upload-artifact v4→v7, download-artifact v4→v8, action-gh-release v2→v3 (all pure Node 20→24 runtime moves; verified against each major's release notes — no caller changes). workflow_dispatch rehearsal on main went green across all three OS build jobs with no Node 20 deprecation annotation remaining. checkout@v7 / setup-python@v6 already current.

- ✅ [CL-0053] **Update `server_control.py:42` restart docstring — still says "python app.py", now stale since `run.sh` execs `launcher.py`.**
  **Layman:** A code comment about restarting the server still names the old startup file; harmless but should be updated to match the new launcher.
  Kind: doc-fix.
  Source: in-session-2026-07-12 CL-0052 Task 5.
  Resolved inline in CL-0052 Task 5 — the server_control.py restart docstring now describes the sys.argv[0] respawn accurately (launcher.py from source / frozen binary when frozen).

- 💭 [CL-0055] **Benign GTK "Failed to load module" messages on terminal launch (no clean fix).**
  The frozen AppImage's bundled GTK reads the user's ~/.config/gtk-3.0/settings.ini, sees KDE's gtk-modules=colorreload-gtk-module:window-decorations-gtk-module, and can't load them from its own bundled module path -> two "Gtk-Message: Failed to load module" lines on stderr. Fully benign (the appindicator tray is windowless; those modules are theme integration). Invisible on desktop-icon launch (no terminal). Investigated: no clean fix — the module list is settings-file-sourced (GTK unions it with the env var, so GTK_MODULES cannot subtract), and the messages are emitted by GTK's C layer to fd2 (can't be filtered from Python without hiding real errors). Pointing the bundled GTK at host modules (GTK_PATH) risks ABI mismatch and isn't portable. Decision: leave as-is unless a clean, portable lever surfaces (e.g. a future pystray/GTK option to skip modules).
  **Layman:** When the app is started from a terminal on some Linux desktops, GTK prints two harmless "couldn't load module" notes; you never see them launching from the desktop icon.
  Kind: investigate.
  Source: in-session-2026-07-12 CL-0052 verification.

- ✅ [CL-0057] **The tray icon is a CI-release-only feature: both the from-source and the local-build paths ship without it.**
  The GI/AppIndicator stack is installed in exactly ONE place —
  .github/workflows/release.yml:26-27 (apt gir1.2-ayatanaappindicator3-0.1,
  python3-gi, GTK) plus its --system-site-packages build venv at line 36,
  all added by a32547b, which touched no packaging script.
  packaging/build-linux.sh contains no --system-site-packages at all; its
  only venv reference is line 7, `for c in ./venv/bin/python python3
  python`, which picks the same gi-less ./venv that run.sh:9-11 creates.
  CI escapes this only because it exports PYTHON=build-venv/bin/python.
  So BOTH non-CI paths lose the tray:

    - From source: ./run.sh logs "system tray unavailable or failed" with
      ImportError: this platform is not supported: No module named 'gi'.
      Verified pre-existing on an unmodified tree (git stash) 2026-08-06.
    - Local AppImage: `bash packaging/build-linux.sh` exits 0 while logging
      "ERROR: Hidden import 'gi.repository.DBus' not found" and the same for
      AyatanaAppIndicator3; the resulting .AppImage serves normally, opens
      the browser, registers NO StatusNotifierItem on the session bus, and
      writes the same ImportError to ~/.config/contact-list/contact-list.log.
      Verified on a built artefact 2026-08-06, not inferred.

  Consequence for the spec: §10's local-build verification step ("launch the
  resulting .AppImage from a clean environment") cannot confirm the tray —
  it never appears there — so it is not a usable pre-release check for
  CL-0052's feature, and INV-3's silent fallback hides all of this.
  Decide between: (a) --system-site-packages in run.sh AND build-linux.sh
  (+ document the apt/zypper prerequisite), or (b) declare the tray a
  release-build-only feature and make INV-3's fallback say so out loud
  instead of logging at INFO. Blocks CL-0059.
  **Layman:** The taskbar icon only exists in the version built by the release robot. Run the app from the source folder, or build it yourself, and it silently starts with no icon at all.
  Kind: fix.
  Source: in-session-2026-08-06 (CL-0056 hand-verification; root cause corrected by the user 2026-08-06 — the earlier diagnosis wrongly named packaging/build-linux.sh).
  Progress (2026-08-06): specced as docs/specs/2026-08-06-tray-delivery-and-page-opening.md (umbrella with CL-0060), accepted after /cold-eyes converged by cap — 3 loops, 2 cold lanes each, 60 findings verified and closed. User chose option (a): --system-site-packages in run.sh (with a one-time rebuild of the existing gi-less venv) plus a loud GI pre-flight in packaging/build-linux.sh, and the distro prerequisite documented. The build script creates no venv of its own, so the flag lands only in run.sh. Prerequisite packages installed on this machine and the approach proven end to end: a --system-site-packages venv running launcher.py registered a real tray item on the session bus (Id 'contact-list', Status Active). Note for the implementer: the pre-flight must probe Gtk 3.0, Gio 2.0 AND DBus 1.0 plus either indicator typelib — DBus is what commit 3c817fc already fixed once — and release.yml's apt list must gain gir1.2-gtk-3.0 and the freedesktop typelib in the same commit, or the new gate can turn a release red.
  Resolved (2026-08-06): run.sh builds its venv with --system-site-packages (rebuilding an existing one once, guarded on both the pyvenv.cfg marker AND the base interpreter still running), plus --ignore-installed at creation so our pinned Flask/Pillow stay in the venv rather than being borrowed from the distro. build-linux.sh gained a pre-flight probing every namespace pystray needs (Gtk 3.0, Gio 2.0, DBus 1.0, AppIndicator3-or-Ayatana), which captures stderr so the failure names the missing typelib. release.yml gained gir1.2-gtk-3.0 + gir1.2-freedesktop so the new gate cannot redden a release on a transitive-dependency change. VERIFIED on real artefacts, not inferred: ./run.sh rebuilt the venv and registered a tray item on the session bus, and a locally built AppImage did the same with no ImportError in its log and no 'Hidden import gi.repository.DBus' line in the build. Follow-up CL-0061 filed for 60 spurious PyInstaller hidden-import errors the gi-capable venv introduces (noise, not breakage).

- ✅ [CL-0058] **Spec INV-6 cites app.py:211 for the loopback bind; the line has moved.**
  docs/specs/2026-07-10-standalone-launchers-design.md INV-6 says
  "matching app.py:211"; the app.run call is at app.py:230 after CL-0056
  (was 217 before it). Pre-existing drift — the citation was already
  stale before this change. Left alone to stay in lane.
  **Layman:** A design document points at a line number in the code that has since shifted, so a reader following the reference lands in the wrong place.
  Kind: doc-fix.
  Source: in-session-2026-08-06 (CL-0056).
  Resolved (2026-09-07): fixed by removing the line number rather than
  correcting it. The bind had moved to app.py:230, then 231, then 244
  during this session's own edits — three moves for one citation, which
  is the argument against the whole form. Every `app.py:<line>` reference
  in docs/specs/ now names the symbol instead (`create_app`'s
  `app.run(host='127.0.0.1', ...)` call, `_check_csrf`, `init_db`,
  `Flask(__name__)`, the `test_config` argument), so none of them can go
  stale on an edit elsewhere in the file.

  The bullet named INV-6's citation; the sweep found the same defect in
  every sibling reference, all equally stale, so they were fixed together
  rather than leaving known-wrong pointers beside a corrected one.

  Two dead anchors found next door and fixed with them: both table-of-
  contents links omitted a heading's trailing parenthetical. Verified by
  doc_integrity over the four edited specs — zero findings.

- ✅ [CL-0060] **Open question: should a manager-started server open a browser at all?**
  launcher.py:106 fires the browser-open on EVERY start that binds,
  including one driven by an external process manager. Deliberate as of
  CL-0056: the user ruled it out of scope ("the manager's problem to solve,
  not yours") and specifically forbade suppressing it via LWSM_MANAGED,
  which may change only whether the tray icon appears -- it is
  unauthenticated, trivially forged and inherited by children, so gating
  anything else on it is a security smell. The decision is the user's and
  is still open; if it lands as "no browser under management", it needs its
  OWN signal, not LWSM_MANAGED. Do not implement either way without asking.
  Evidence available: pointing BROWSER at a recording script during CL-0056
  verification showed exactly one open per managed start (see CLAUDE.md
  "Verifying a launch by hand" for the technique).
  **Layman:** When an external tool starts the app, a browser window pops up. Whether that should happen is still undecided.
  Kind: investigate.
  Source: in-session-2026-08-06 (user's open decision, recorded before context clear).
  Resolved (2026-08-06): decided by the user and specced in docs/specs/2026-08-06-tray-delivery-and-page-opening.md. The site is NOT opened automatically — "I don't want the site automatically opened. That is why I wanted the tray icon or LWSM to be able to open the page." The startup auto-open (_open_when_ready + _OPEN_DEADLINE_S) is deleted outright. Two narrow exceptions survive, both user-initiated or last-resort: the single-instance hand-off still opens on a second launch (the user confirmed one instance at a time), and a start whose TRAY FAILS opens the browser, because the review found that without it a frozen windowed build on a tray-less desktop (GNOME without an extension) would have no icon, no tab and no visible URL — _emit no-ops when console=False — leaving a running server the user cannot reach. Crucially this needs NO new signal: the managed path returns before the tray block, so LWSM_MANAGED still gates only the tray icon and nothing was built on an unauthenticated variable. Locked by INV-4, INV-8 and INV-9.
  Resolved (2026-08-06): _open_when_ready and _OPEN_DEADLINE_S deleted along with the daemon poll thread; the surviving open sits inside the tray-failure except branch only. A start whose tray comes up opens nothing (INV-4); a start whose tray fails opens the page (INV-8), because a frozen windowed build has no console to print its URL to and would otherwise be unreachable; a managed start opens nothing either way (INV-9), since it returns before the tray block. No new env var or flag was needed, so nothing is gated on the forgeable LWSM_MANAGED beyond the tray icon. VERIFIED with the browser-open recorded rather than merely unobserved: both ./run.sh and the built AppImage opened nothing on a normal start.

- ✅ [CL-0064] **Decide whether clearing a field locally should push the deletion to Google.**
  A field the user empties is omitted from both the request body and
  `updatePersonFields`, so Google never hears about it and keeps the old
  value; the next pull then re-imports that value locally and the
  deletion silently reverts. The spec's conflict rule promises "local
  wins", and under this a clearing edit can never win. The same shape
  applies to the birthday, address and organization custom fields.

  QUEUED RATHER THAN FIXED: this is a decision, not an edit. Pushing an
  empty value deletes data on the Google side, which is exactly what
  INV-2 ("a push never removes a value the app does not manage") is
  guarding against -- so the two readings pull opposite ways and the
  wrong choice destroys data. Settle the semantics, record them in the
  spec, then implement.
  Decided (2026-09-20, user): push the clear, scoped to the slot the app
  manages. Clearing a synced field locally clears index 0 of that
  field's value list on Google and leaves index 1+ untouched. That is
  what INV-2 actually says -- it is a MULTI-VALUE preservation rule ("a
  push never removes a value the app does not manage"), and index 0 is
  precisely the value the app does manage. What conflicts is the blanket
  "**no deletions** are ever sent (S2)" cell in the spec's risk table,
  which overstates INV-2; that cell needs amending. Amending it changes
  direction for work not yet built, so the spec edit takes CLAUDE.md
  rule 14's cold-read gate before implementation.
  Resolved (2026-09-20). Spec first: §6.1 and INV-8 added to docs/specs/2026-07-02-two-way-google-sync.md, gated with review-contract (one loop at the user's instruction, two cold lanes, 5 verified, 5 fixed, 0 dismissed -- loop 5 in the spec's new §16 log). Both lanes independently caught a data-loss bug in the FIRST draft of the rule: as written it would have deleted the organizations entry off every type='company' contact on Google, because §6 says the app does not manage that field for them, so their local value is permanently empty and the draft read that as a clear. Lane A generalised it -- nothing records WHICH fields a save cleared, since _write_contact re-inserts custom fields wholesale, so 'empty locally' cannot by itself mean 'cleared'.

  The shipped rule is therefore scoped: email, phone and notes are clearable, because _upsert_person takes those three from Google's entry 0 unconditionally. names, birthdays, addresses and organizations are never cleared by a push -- a name is never empty (the form rejects one), the import drops a birthday without month+day and an address without formattedValue, and organizations is not managed at all for a company contact. Clearing one of the three removes Google's entry 0 and sends the rest, so entries [1:] survive (INV-2); empty on both sides still writes nothing.

  Five tests, each proven red against a reverted fix, files restored byte-identical. Two mutations were needed because the fix fails in opposite directions: reverting to omit-when-empty reddens the clear tests, and making organizations clearable reddens the company test -- the exact shape the lanes predicted.

  NOT VERIFIED HERE, and it needs a real sync: that the People API treats a shortened value list as a removal. No Google credentials on this machine. §6 has asserted 'updateContact replaces the entire value list' since two-way sync shipped and this builds on it, but nothing in this session executed it. Watch the first clear against a real account.

  Gates: ./local-ci.sh green on 3.12/3.13/3.14, 442 tests.
  Decision (2026-09-25): the user will run the live check themselves, and
  has the steps: make a throwaway Google contact with a phone and an
  email, sync, empty the phone in the app, sync again, and confirm on
  contacts.google.com that the phone is gone and the email stayed. If the
  phone survives, the People API does not treat a shortened list as a
  removal and this fix needs another approach. Do not re-ask; wait for
  the user's result.
  **Layman:** If you delete someone's phone number here, Google keeps its copy and puts it back on the next sync.
  Kind: investigate.
  Source: review-code 2026-09-07 (google-sync lane); queued by close-findings.

- ✅ [CL-0066] **Contact list pays a full table scan and per-row phone parsing on every render.**
  Four findings, one subject -- all measured against DESIGN §7.1's own
  targets:

    - `get_letter_counts` groups on `first_letter(name)`, a Python
      callback registered in db.py. SQLite cannot index an
      application-defined function, so every contact-list render scans
      the table with one interpreter round trip per row, and the
      `?letter=` filter scans the same way. §7.2 promises indexes on
      WHERE/ORDER BY columns; a UDF in the predicate defeats that by
      construction. Remedy: a stored first-letter column, indexed.
    - `find_duplicates` and `find_all_duplicates` run
      `phoneutil.normalize_e164` per row with no caching, on every
      contact create and update. Remedy: store the E.164 form in an
      indexed column.
    - `idx_contacts_email` can never be used: every email lookup wraps
      the column in LOWER() and search uses a leading-wildcard LIKE. It
      is maintained on every write and serves nothing.
    - `/contacts/duplicates` and `/contacts/birthdays` neither paginate
      nor bound their result set, against §7.2's "all list endpoints
      paginate".

  Found independently by two lanes.
  Resolved (2026-09-20): all four findings closed. Migration 009 adds contact_lookup(contact_id, letter, phone_key) with an index on each key. models.sync_lookup maintains both inside the same transaction as every write to contacts.name or contacts.phone -- create, update, merge, both import branches and the Google sync pull; backfill_lookup runs at startup for rows written before the migration or by anything outside the app; rebuild_phone_keys re-derives the column when phone_region changes, since the E.164 form depends on it. idx_contacts_email became an index on the LOWER(email) EXPRESSION rather than being dropped -- same write cost, and the duplicate scan's GROUP BY and per-group lookup both use it. idx_contacts_phone was dropped: removing find_duplicates' unparseable-phone fallback left it with no reader. The duplicates and birthdays endpoints now cap at 200 and report truncation rather than showing a prefix as if complete.

  Measured, not assumed: EXPLAIN QUERY PLAN on a real database shows letter counts, the letter filter, the phone lookup, the phone grouping and both email queries each using an index; before this every one of them was a full table scan, four of them with a Python call per row.

  One defect found and fixed during the work: the first cut read the phone region from a passed-in argument while the stored keys were derived from the settings table, so a caller supplying a different region computed a key that could not match any stored one. An existing test caught it. find_duplicates and find_all_duplicates no longer take a region -- the settings table is the single source.

  Gates: ./local-ci.sh green on 3.12/3.13/3.14, 437 tests (9 new), doc_integrity clean. Each new test was proven red against its reverted fix and the files restored byte-identical. DESIGN.md 4.1 and the new 4.7 record the schema as built.
  **Layman:** The contact list does far more work per page than it needs to, and it gets worse as the address book grows.
  Kind: perf.
  Source: review-code 2026-09-07 (data-layer + routes-contacts lanes).

- ✅ [CL-0071] **Photo writes are not atomic and can destroy the existing photo on a failed replace.**
  Two findings in `photos.py`:

    - `save_photo` deletes the previous file BEFORE opening the new one
      for writing. If that write fails, the old photo is already gone
      while the database still names it, so the avatar 404s permanently.
      The thumbnail path a few lines up does this correctly, with a temp
      file and `os.replace` -- the original does not.
    - The thumbnail temp name is unique per PROCESS, not per writer. Two
      concurrent requests for the same avatar share one temp path, so
      one can truncate the file while the other is between write and
      rename, promoting a half-written image that then persists because
      the existence check never regenerates it. The docstring's
      atomicity claim is true of the rename and false of the temp file.
  Resolved (2026-09-07): both halves. save_photo now writes the new
  file to a temp and os.replace's it into position before removing the
  old one, so a failure in between can no longer leave the contact with
  no photo while the database still names one. _write_thumbnail uses
  tempfile.mkstemp instead of a per-process name, so two concurrent
  regenerations of the same avatar cannot share a path and promote a
  half-written image.

  Verified by simulating the failure rather than reasoning about it: with
  os.replace raising, the existing photo is still present and
  byte-identical and no temp file is left behind. Regression tests proven
  red against the old code -- the preservation test failed with
  FileNotFoundError, because the old photo was already gone.
  **Layman:** Replacing a contact photo deletes the old one first, so if the new one fails to save you lose both.
  Kind: fix.
  Source: review-code 2026-09-07 (google-sync lane).

- ✅ [CL-0072] **Contact search terms are written to the log file, and pages carrying contact data are cacheable.**
  Two findings, both privacy rather than a breach:

    - The root logger is pinned to INFO, which is the level Werkzeug's
      request logger uses, so every request line -- including the query
      string -- is logged. Contact search covers name, email, phone and
      notes, and on a frozen build those lines persist to a rotating log
      under the config directory. No document says that file holds
      contact data, and the file is created with the process umask
      rather than 0600 as the token file is. Remedy: raise the Werkzeug
      logger's level, or strip the query string.
    - No `Cache-Control` header is set, so contact detail pages land in
      the browser's on-disk cache. Remedy: `no-store` on the response.

  Found by two lanes independently.
  Resolved (2026-09-07): both halves. Werkzeug's own logger is raised to
  WARNING rather than the root's, so the request line carrying the search
  query string is no longer written to the log file while our own INFO
  lines are unaffected. Contact pages set Cache-Control: no-store.

  Applied with setdefault so the photo route's deliberate one-day
  max-age (CL-0034) is untouched -- verified on the running app: the
  photo response still carries public, max-age=86400 while the page it
  sits on carries no-store.
  **Layman:** What you type into the search box gets written to a log file on disk, and contact pages can sit in the browser cache.
  Kind: security.
  Source: review-code 2026-09-07 (app-core + process-lifecycle lanes).

- ✅ [CL-0073] **The confirmation dialog on every destructive action has no dialog semantics.**
  The modal gates delete contact, bulk delete, disconnect Google,
  restart server and shut down server. It carries no `role`, no
  `aria-modal` and no `aria-labelledby`, so the question in the message
  paragraph is never announced; there is no Escape handler and no focus
  trap, and nothing restores focus to the trigger on cancel.

  Related accessibility findings from the same two lanes, same subject:
  the file input and the column-mapping selects on the import page have
  no labels; the merge page's tags input lost the label its twin on the
  contact form has; the merge radio groups have no fieldset/legend; the
  sortable column headers convey state only by a glyph, with no
  `aria-sort`; the three single-character keyboard shortcuts have no
  modifier guard, so Ctrl+S is swallowed; and the selection count
  changes with no live region.

  The project names no accessibility standard, so none of these was
  raised above the level general principles support.
  Resolved (2026-09-20) for the headline item only -- read the scope below before treating this bullet as fully closed.

  The confirmation dialog now carries role="alertdialog", aria-modal="true" and aria-labelledby="confirm-message", so a screen reader reads what is being confirmed instead of "Confirm, button". Three behaviours back that up, because aria-modal is a promise about the rest of the page: one closeModal helper behind all four dismissal paths that restores focus to the opener, a Tab/Shift+Tab focus trap between the two buttons, and an early return in the global keydown handler while the dialog is open -- without that the single-character shortcuts still fired underneath it, so pressing "n" at a delete prompt navigated to /contacts/new and left the promise unresolved.

  CORRECTION to this bullet's own text: it claimed "there is no Escape handler". There was one, in the Escape branch of the shortcut handler; verified against the pre-change file. The claim was wrong when filed.

  STILL OPEN, and not covered by this fix -- the other findings in this bullet: the import page's file input and column-mapping selects, the merge page's tags label, the merge radio fieldset/legend, aria-sort on the sortable headers, the modifier guard on the three shortcuts, and the live region for the selection count.

  COVERAGE GAP, stated rather than left to be found: only the markup is tested, via a rendered-page assertion proven red against the reverted attributes. The focus restore, the focus trap and the shortcut suppression are JavaScript and rest on `node --check` and on reading -- the project ships no JS test runner and adding one is a new dependency under DESIGN.md §3.

  Implemented by a peer session under a scope fence; reviewed, tested and committed here. Gates: ./local-ci.sh green on 3.12/3.13/3.14, 443 tests.
  The six findings listed as STILL OPEN above are now tracked as
  CL-0084, so they are not lost inside a bullet marked shipped. This
  bullet is closed on its headline item -- the confirm dialog -- and
  nothing else.
  **Layman:** Someone using a screen reader is asked to confirm deleting a contact and hears only "Confirm, button" — never what they are deleting.
  Kind: accessibility.
  Source: review-code 2026-09-07 (templates + frontend-js lanes).

- ✅ [CL-0080] **Google sync was dead in the frozen build: google.oauth2 was never bundled.**
  Found by launching a locally built artefact and opening the page,
  which is the only way it could have been found: every static check and
  every one of the 428 tests passes, because they all run from source
  where the import resolves.

  Symptom: `GET /sync` returned 500 in the frozen app, with
  `ModuleNotFoundError: No module named 'google.oauth2'` in
  ~/.config/contact-list/contact-list.log. `is_authenticated` is called
  on that page, and it reaches `_token_has_write_scope`, which imports
  `google.oauth2.credentials`.

  Cause, and it is the same one as CL-0061 one layer deeper. `google` is
  a namespace package. run.sh builds its venv with
  --system-site-packages, which CL-0057 requires so the tray can import
  the system PyGObject, and the distro ships its own
  site-packages/google as a REGULAR package -- an `__init__.py` calling
  pkgutil.extend_path. Under PEP 420 a regular package found anywhere on
  sys.path wins outright over the namespace portions on earlier entries,
  so `google` resolved to the distro copy, which carries neither `auth`
  nor `oauth2`. PyInstaller could not see either. `google.auth` was
  listed in the spec's collect_all loop and so was bundled anyway;
  `google.oauth2` was not listed, google_sync.py imports it only inside
  function bodies, and nothing else dragged it in.

  Fix: name `google.oauth2` in the collect_all loop alongside
  `google.auth`. Verified on a real artefact -- /sync, /contacts and
  /settings all 200, no errors in the frozen app's log.

  This is what CL-0061 predicted: sixty spurious "Hidden import not
  found" lines per build made a real one invisible. The real one was not
  even in that list, because the missing import was never declared.

  OPEN QUESTION for whoever picks up CL-0061: whether the CI-built
  release was affected too. release.yml's build-linux also uses
  --system-site-packages, so it depends on whether ubuntu-latest ships a
  regular `google` package the way this openSUSE box does. Not settled
  here; it needs a CI build to answer.
  Resolved (2026-09-20): the CI-built release was NOT affected.
  Reproduced release.yml's build-linux environment in a throwaway
  ubuntu:24.04 container with its exact apt list, then created the same
  `python3 -m venv --system-site-packages` and pip-installed the Google
  deps. `importlib.util.find_spec('google')` on the system interpreter
  returned None -- Ubuntu ships no `google` package at all, regular or
  namespace -- so there is nothing for the venv's namespace portion to
  lose to. In the venv, `google` resolved to the venv's own
  site-packages and `google.auth`, `google.oauth2` and
  `google.oauth2.credentials` all imported. The defect was specific to
  this openSUSE box, which ships site-packages/google as a REGULAR
  package. Caveat: GitHub's runner image preinstalls software the bare
  base image does not, so this is strong evidence rather than proof; a
  preinstalled regular `google` would still win under PEP 420. The
  shipped fix is unconditional either way, so no release needs yanking.
  **Layman:** In the downloadable app, opening the Google Sync page showed an error instead of the page. It never worked there.
  Kind: fix.
  Source: in-session-2026-09-07 (found by running a frozen build during verify-delivery, not by reading).

- ✅ [CL-0085] **Split CLAUDE.md's reasoning into docs/history/claude-md.md.**
  CLAUDE.md states what is true now and what a breach looks like. The
  argument that settled a rule moves to docs/history/claude-md.md,
  linked from the foot. Trap warnings keep their failure-mode clause,
  because that clause is itself what a breach looks like.
  Resolved (2026-09-21): the arguments behind the local-CI mirror rule,
  the documentation-only skip, and the two figures that now live in
  DESIGN.md and pyproject.toml moved to docs/history/claude-md.md,
  linked from the foot of CLAUDE.md. Every instruction stayed, checked
  paragraph by paragraph against the diff. The launch-verification traps
  kept their failure-mode clauses, because that clause is what a breach
  looks like.
  **Layman:** The project's instruction file keeps the rules; the arguments behind them move to a history file it links to.
  Kind: doc.
  Source: user-request-2026-09-21.

- ✅ [CL-0086] **Design documents cite source line numbers that no longer resolve, and two describe superseded state in the present tense.**
  db.py is shorter than the lines three documents cite. The convention
  this project already adopted is to name the symbol, so these become
  db.py::init_db. Separately, the launcher spec and plan describe the
  state before their own change in the present tense, so they read as
  claims about the tree today. Past tense keeps them true as records.
  One stray code fence closes nothing.
  Resolved (2026-09-21): the citations that pointed past the end of a
  file now name the symbol -- db.py::init_db, db.py::get_db,
  app.py::create_app, migrations/001_initial.sql, and the icon link in
  templates/base.html. The launcher spec and plan describe their own
  pre-change state in the past tense, so they read as records rather
  than as claims about the tree today. One stray code fence removed. The
  wider population of line citations that still resolve is CL-0087.
  **Layman:** Some design documents point at lines that no longer exist, and two say a file is still in use after the same document retired it.
  Kind: doc-fix.
  Source: check-doc-run-2026-09-21.
  Evidence: docs/specs/2026-07-10-standalone-launchers-design.md, docs/specs/2026-07-01-import-export-merge-design.md, docs/plans/2026-07-10-standalone-launchers.md, docs/specs/2026-08-06-tray-delivery-and-page-opening.md, docs/superpowers/specs/2026-06-30-settings-page-design.md

- ✅ [CL-0092] **Custom-field name and value boxes have no label a screen reader can read.**
  templates/contact_form.html renders cf_name / cf_value inputs with a placeholder
  only (no <label>, no aria-label); static/app.js builds the same rows for
  new fields. The drag handle is a <span> with aria-label and no role, so it
  is likely ignored and is not keyboard-reachable. Server-rendered Remove
  buttons say only "Remove"; the JS-built ones say which field.
  Resolved (2026-10-02): aria-label on both inputs (template and
  JS-built rows) and on the server-rendered Remove button; drag handle
  aria-hidden. Test: TestCustomFieldLabels (red before, green after).
  JS-built rows untested: no JS runner (CL-0073).
  **Layman:** On the contact form, the two boxes for a custom field show only grey hint text, so a screen reader may not say what they are for.
  Kind: accessibility.
  Source: in-session-2026-10-02 website About-page check.

- ✅ [CL-0093] **vCard export puts a person's whole name in the family-name slot of N.**
  vcard.py writes N:{full name};;;; for an individual. Apps that build display
  name or sort order from N rather than FN read the whole name as the family
  name. No test opens an exported file in another app; the fix wants a
  name split (or FN-only fallback) and a check against a real reader.
  Resolved (2026-10-02): spec
  docs/specs/2026-07-01-import-export-merge-design.md §3.1 amended and
  gated (loop 3, one loop); vcard.iter_emit splits at the last word, a
  one-word name goes in given. Tests: test_n_splits_at_the_last_word,
  test_split_name_round_trips_as_an_individual. Still unverified:
  opening an export in a real other app, which this machine cannot run.
  **Layman:** Phones and mail apps that sort by surname may file "Amara Okafor" under a surname of "Amara Okafor".
  Kind: fix.
  Source: in-session-2026-10-02 website About-page check.

- ✅ [CL-0094] **README says CSV export covers everything; it writes only the main fields.**
  README.md Import / export says CSV exports "everything"; routes/import_export.py
  writes Name, Type, Email, Phone, Notes, Created, Updated only. Either
  correct the README or export custom fields and tags.
  Resolved (2026-10-02): README now says the CSV export holds the main
  fields, custom fields go out in vCard, and tags are not exported
  (vcard.py writes no CATEGORIES).
  **Layman:** The README promises a full CSV export, but custom fields and tags are left out of it.
  Kind: doc-fix.
  Source: in-session-2026-10-02 website About-page check.

- 📋 [CL-0095] **Unverified: does the tray fail, and so open the browser, on GNOME without an AppIndicator extension?**
  launcher.py opens the browser only when tray.run_tray raises. If pystray
  starts without error on GNOME and shows no icon, the user gets no icon and
  no tab. README and the website both make the GNOME claim. Needs a run on
  stock GNOME.
  Progress (2026-10-08): the user chose to soften the claim until it
  is tested. README now says GNOME is untested and tells GNOME users to
  add the AppIndicator extension or open the page themselves. The
  website session was sent matching text. Still open: a run on stock
  GNOME.
  **Layman:** The app promises to open the browser when a desktop has no tray, but nobody has checked that it notices the missing tray on GNOME.
  Kind: investigate.
  Source: in-session-2026-10-02 website About-page check.

- ✅ [CL-0096] **versioning-overrides.md leaves three breaking-change surfaces undecided.**
  Filed outside the gated change (CL-0091 edited only the database bullet).
  Both lanes, [Q3]:
  1. "the GET page URLs in DESIGN.md §9 — people bookmark them" does not say
     whether DESIGN.md §9.1's query parameters (q, type, letter, tag, page,
     per_page, sort, dir, and the sort values) are part of the surface.
  One lane each, [Q3]:
  2. "What sync writes to Google" points at DESIGN.md §8.2's table, which is
     written Google-to-local and has a row (organizations[0].name -> "type=
     company or custom field") that leaves the written set open; google_sync.py
     pushes organizations only from the explicit custom field.
  3. "keep their names and meaning" does not say whether narrowing the values
     an environment variable accepts (MIN_SECRET_KEY_LEN = 32 in config.py,
     PORT's 1024-65535 range) is breaking.
  Resolved (2026-10-02): §9.1 query parameter names and values are part
  of the URL surface; the Google surface is the fields in
  google_sync._MANAGED_FIELDS; narrowing an environment variable's
  accepted values is breaking, widening is not.
  Release note: none (versioning standard only).
  **Layman:** The list of things a release must not break is unclear on three points, so two people could disagree on whether a change needs a major version.
  Kind: review-fix.
  Source: review-contract-2026-10-02 versioning-overrides loop 2.

- ✅ [CL-0097] **A saved CSV column mapping loses the choice for a second column with the same header.**
  Filed outside the gated change (CL-0093 amended only §3.1's N line).
  Verified 2026-10-02:
  1. [Q3, code defect] routes/import_export.py saves the profile as
     {headers[i]: mapping[i]}, so two columns sharing a header keep one
     target; pre-fill (profile['mapping'][h]) then applies it to both. The
     spec's import_profiles.mapping comment ("JSON: {source_header:
     target}") prescribes the same lossy shape, though §2.6 supports
     duplicate headers. Fix: key by column index (header_signature already
     pins the layout) or store an ordered list.
  2. [Q2, spec wording] §2.6 says header_signature uses "the raw ordered
     header list"; §2.4 and importer.header_signature strip and lower-case.
     The code follows §2.4; §2.6 should say so.
  3. [Q3, unverified] §8's 1 MiB decoded-body limit does not say bytes or
     characters, nor how the urlencoded csv_text re-post inflates; one
     reading lets Apply return 413 on input Upload accepted. Needs a
     measurement with multi-byte text.
  Dismissed while verifying: "never a collision on idx_cf_unique" holds
  (importer's label loop bumps n until unique, case-insensitive); vCard
  skip count exists (routes/import_export.py counts unusable cards).
  Resolved (2026-10-02): profiles store one target per column (a
  header-keyed profile still loads); spec §2.4/§2.6 corrected. Item 3
  measured: urlencoded csv_text grows 3x per byte (6x per line break
  after CRLF), so the mapping form now posts multipart, bounding the
  re-post at 2x. Tests: TestImportProfileColumns.
  **Layman:** If a spreadsheet has two columns with the same heading, the app forgets how you matched one of them the next time you import it.
  Kind: review-fix.
  Source: review-contract-2026-10-02 import-export spec loop 3 (out of radius).

- 📋 [CL-0099] **Unverified: does a Google contact photo's URL stay the same across syncs?**
  Waiting on the user's next Google sync. Answer by comparing a
  contact's photo URL before and after a re-sync.
  **Layman:** Nobody has checked whether Google keeps the same web address for a contact's photo each time we sync.
  Kind: investigate.
  Source: user-decision-2026-10-08 (from handoff note).

- 📋 [CL-0100] **Unverified: does Google accept a birthday with no year (BDAY --MM-DD)?**
  Waiting on the user's next Google sync. Answer by exporting a contact
  with a yearless birthday and checking how Google shows it.
  **Layman:** Nobody has checked whether Google accepts a birthday saved without a year.
  Kind: investigate.
  Source: user-decision-2026-10-08 (from handoff note).

- ✅ [CL-0101] **Hand-check before the next release: delete confirm on a second click, and the Duplicates card view.**
  A second click on delete must still ask for confirmation. The
  Duplicates card view must lay out every group. Both have automated
  tests; this is the user's browser check, run before the next release.
  Also look at, in the same pass: the floating selection bar from
  CL-0102, including at phone width, which nobody has checked; and the
  new About page from CL-0103.
  Pre-check (2026-10-31, Claude in Firefox, scripted clicks, throwaway
  data): delete asked again on the second and third clicks; Duplicates
  card view laid out both groups; the selection bar moved no row and
  fitted at 500 px; About page read correctly. Not checked: real phone
  width, as this Firefox window would not go below 500 px; and the
  second delete click by a real mouse. Still the user's check.
  Hand-check done by the user on 2026-12-12: no problems found.
  Release note: none (hand-check, no change).
  **Layman:** Before the next release, click through two screens by hand to confirm they behave.
  Kind: test.
  Source: user-decision-2026-10-08 (from handoff note).

- ✅ [CL-0102] **Ticking a row's box pushes the table down, so the next quick click unticks it.**
  The bulk bar (`#bulk-bar`, "N selected · Merge · Delete · Clear")
  is `hidden` until the first tick, then appears ABOVE the table in the
  page flow. On /contacts/duplicates at 1920x1080 and 150% zoom it moved
  every row down about 87 px. A click aimed at row 2 then lands on row
  1's box, unticks it, and the bar hides again: net nothing selected.
  Seen 2026-10-15 in both Firefox and Chrome while scripting trailer
  footage; one tick alone works. The contacts list uses the same bar.
  Fix: reserve the bar's space, or overlay it, so a tick moves nothing.
  Resolved (2026-10-15): .bulk-bar is now position: fixed at the bottom
  centre, out of the page flow, so a tick moves no row. Verified by two
  quick ticks in Firefox (both stay ticked); test
  test_bulk_bar_appearing_moves_no_rows.
  **Layman:** When you tick one contact, the list jumps down, so your next click can untick it instead of ticking the next one.
  Kind: fix.
  Source: in-session-2026-10-15 trailer recording.

- ✅ [CL-0103] **Tell the website session which release first carries the About page and Google disclaimer.**
  The About page, and the disclaimer there, on the Google Sync page and
  in the README, are built and unreleased. The website session asked for
  the version once it ships. The wording is unchanged from what it
  suggested. When that release is out, message
  ants-projects-hub-website, then close this.
  1.3.0 (2026-12-12) carries the About page and disclaimer. Told
  ants-projects-hub-website by inbox message 3142.
  **Layman:** The website is waiting to hear which release includes the "not made by Google" notice.
  Kind: chore.
  Source: user-decision-2026-10-31; ants-projects-hub-website request 2026-10-16.

- ✅ [CL-0104] **The back-to-top button shows on every page, even unscrolled.**
  app.js sets backToTop.hidden while scrollY is under 400, but
  .back-to-top has display: flex in style.css, which beats the browser's
  [hidden] rule. Seen 2026-10-31 at scroll 0 on /about and /sync in
  Firefox. Same fault as CL-0090: add .back-to-top[hidden] beside
  .bulk-bar[hidden], and extend test_stylesheet_scopes_nav_and_honours_hidden.
  Resolved (2026-10-31): added .back-to-top[hidden] { display: none; }.
  Firefox: hidden at scroll 0, shown at 1000, hidden again after the
  click; test_stylesheet_scopes_nav_and_honours_hidden extended.
  **Layman:** The round arrow button in the corner should only appear after you scroll down, but it is always there.
  Kind: fix.
  Source: in-session-2026-10-31 About page visual check.

- ✅ [CL-0105] **Dropdowns show no arrow, because the security policy blocks the arrow image.**
  style.css drew the select arrow from a data: URL with appearance: none.
  The CSP's default-src 'self' blocks data: images, so Firefox logged an
  error and drew nothing. Present since the first public release.
  Resolved (2026-10-31): the arrow is now static/select-arrow.svg, and
  the CSP is unchanged. Firefox shows the arrow with no console error;
  test test_stylesheet_images_load_under_the_csp.
  **Layman:** Dropdown menus had no little arrow, so they looked like plain text boxes.
  Kind: fix.
  Source: in-session-2026-10-31 CL-0101 pre-check.

- ✅ [CL-0106] **In card view, a card's left edge has no visible border line.**
  body.view-card tbody tr sets border-left: 3px solid transparent, which
  keeps room for the hover accent, so the other three sides have a line
  and the left has none. Seen on /contacts/duplicates in Firefox. Purely
  cosmetic. Could use the border colour at rest and the accent on hover.
  Weekly considered review 2026-12-12: moved to planned. The fix is
  known and small (border colour at rest, accent on hover).
  Batch FE-1 of the 2026-12-12 full review fix plan.
  **Layman:** Contact cards have an outline on three sides, and the left side looks slightly unfinished until you hover.
  Kind: ux.
  Source: in-session-2026-10-31 CL-0101 pre-check.

- ✅ [CL-0107] **Close the shell lane of the readability review.**
  Lane file: docs/reviews/review-readability-2026-10-31/lane-03-shell.md. Ledger: closed-shell.md.
  Closed the shell lane: comments corrected, secret-key save fixed for
  Windows, CSRF covers all unsafe methods, version-drift check shared,
  dead constant removed. Queued CL-0108, CL-0109, CL-0110. Ledger:
  docs/reviews/review-readability-2026-10-31/closed-shell.md.
  **Layman:** Tidy the launcher, config and build scripts so comments match the code, and fix the small bugs found on the way.
  Kind: review-fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0108] **Stop the tray when the server stops (signal or crash).**
  Done: tray.TrayStopper is handed to run_tray; the server thread stops the
  icon whenever serve_forever ends, so the stop never runs in a signal
  handler. A crash exits 1. Tests: tests/test_tray_stops_with_server.py.
  Checked by hand on KDE Plasma Wayland, 2026-11-05: before the fix the app
  was still running 10 s after SIGTERM; after it, it exits at once.
  **Layman:** If the server dies or is told to quit from outside, the tray icon can stay up in front of nothing.
  Kind: fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0109] **Derive the settings choices once instead of keeping three hand copies.**
  Done: settings.py holds DENSITIES, VIEWS, SORTS and SORT_DIRS; _ALLOWED
  and the Settings page's selects derive from them. models.SORT_COLUMNS is
  held equal to SORTS by a test. Default type was already derived, not
  hand-copied. The rendered page is unchanged apart from whitespace.
  Tests: TestChoicesHaveOneHome in tests/test_settings.py.
  Release note: none (internal refactor).
  **Layman:** The allowed sort, density and view choices are typed out in three places, so adding one can silently half-work.
  Kind: refactor.
  Source: review-readability 2026-10-31.

- ✅ [CL-0110] **Harden three shell-script edge cases found by the readability review.**
  Done, each shown failing first by hand on 2026-11-05.
  (1) pre-push: a tag, no-base or diff-failure ref now sets run_anyway
  and reads on, so every pushed ref gets the is-it-HEAD check. Repro: a
  tag at HEAD then an older branch; before, exit 0; after, refused.
  (2) local-ci.sh: the tree is hashed before the run and again after; a
  change in between records no pass. Repro: a file added mid-run; before,
  its tree was recorded; after, "Not recording a pass".
  (3) build-linux.sh and wine-setup.sh: a checksum mismatch deletes the
  cached file and says to run again, so the next run fetches a fresh
  copy. Repro: a corrupt cached file; before, it failed on every run.
  Release note: none (developer scripts and push hook only).
  **Layman:** Three small gaps in the push hook and build scripts that only bite in unusual runs.
  Kind: fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0111] **Readability review 2026-10-31: close the data lane.**
  Lane file docs/reviews/review-readability-2026-10-31/lane-01-data.md; ledger closed-data.md.
  Closed: photo thumbnail 500/stale bug, vCard repeated label, CSV
  mapping IndexError, migration encoding, one VALID_CONTACT_TYPES, one
  custom-field insert helper, import_contact split, vcard.parse card
  docs, comment fixes. Queued CL-0112, CL-0113. Ledger:
  docs/reviews/review-readability-2026-10-31/closed-data.md.
  **Layman:** Tidy the code that stores contacts, photos and imports so the next person can follow it, and fix a photo bug found on the way.
  Kind: review-fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0112] **CSV import keeps a row with an email and no name, storing an empty name.**
  Decided by the user 2026-11-05: keep the row and use the email as the
  name. Done: importer.apply_mapping names an email-only row by its email.
  Seen failing first. Test: test_email_only_row_uses_the_email_as_name in
  tests/test_importer.py.
  **Layman:** A CSV row that has an email but no name creates a contact with a blank name, unlike every other way of adding a contact.
  Kind: fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0113] **Google pull may fail on a linked contact that has a local field named Birthday, Address or Organization in other letter case.**
  google_sync._upsert_person deletes the old birthday/address/organization custom fields with a case-sensitive IN list, but idx_cf_unique is NOCASE, so inserting 'birthday' next to a local 'Birthday' violates it. Not reproduced here (needs a two-way-sync fixture). Fix is LOWER(field_name) IN (...), but that also deletes the user's own differently-cased field on sync; decide that first. Lane: routes-sync owns google_sync.py.
  Reproduced with a local 'Birthday' field (IntegrityError, contact
  skipped on pull); fixed by LOWER(field_name) in the pull's delete.
  Deleting a differently-cased field matches the push, which already
  reads these fields case-insensitively. Closed under CL-0114.
  **Layman:** A Google sync could hit a database error for a contact that has a hand-typed field such as "Birthday" with a capital letter.
  Kind: fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0114] **Readability review 2026-10-31: close the routes-sync lane.**
  Lane file docs/reviews/review-readability-2026-10-31/lane-02-routes-sync.md; ledger closed-routes-sync.md.
  Closed: Disconnect now really revokes (creds.revoke did not exist);
  sync baseline advances only on a clean push; case-insensitive pull
  delete (CL-0113); one import loop with counted refusals; page-size and
  size-limit messages follow their constants; google_auth takes paths
  from config; one selected-ids parser; merge helper lifted; comment
  fixes. Queued CL-0115 to CL-0118. Ledger:
  docs/reviews/review-readability-2026-10-31/closed-routes-sync.md.
  Correction 2026-10-31 (cold review): "sync baseline advances only on a
  clean push" was too broad. The baseline is now held only when an edit
  to a linked contact is left unpushed; refused creates and pull skips
  never hold it. Also: revoke survives a bad proxy reply, numbered
  import labels fit the 64-character cap, a vCard/CSV row over the field
  cap imports with a warning, huge selected ids are ignored. Residual
  cost queued as CL-0121. Ledger:
  docs/reviews/review-readability-2026-10-31/closed-cold-review.md.
  **Layman:** Tidy the web routes and Google sync code, and fix the sync bugs found on the way.
  Kind: review-fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0115] **A Google-pulled contact can exceed the field length caps, and a later edit is refused until it is shortened.**
  Decided by the user 2026-11-05: keep the Google value as sent (no
  truncation); a later edit allows an over-long field the user did not
  change. Done: models.field_over_cap skips the cap for a value equal to
  the stored one (line endings and outer spaces ignored); _write_contact
  and the edit form both pass the stored row. A changed long value and a
  new contact are still refused. Seen failing first. Tests:
  tests/test_long_google_fields.py. Not checked in a real browser: the
  form's maxlength should not block an untouched pre-filled value, per
  the HTML standard's rule that it applies only to user edits.
  **Layman:** A very long name or note from Google can be saved, but editing that contact is refused until the long value is trimmed.
  Kind: fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0116] **Sync error page shows no counts although the sync returns what it committed.**
  routes/sync.py start_sync flashes only 'Sync failed: ...' when SyncResult.error is set, though google_sync returns pulled/created counts for the work done before the error. Show them.
  Shipped 2026-11-05: routes/sync.py start_sync adds 'Before it stopped:
  <counts>' to the error flash when the run did any work (_did_any_work,
  _summary_parts). Tests: TestSyncFailedMessageShowsWhatWasDone.
  **Layman:** When a sync stops part-way the message does not say how many contacts were already imported.
  Kind: ux.
  Source: review-readability 2026-10-31.

- ✅ [CL-0117] **Any non-rate-limit 403 from the People API tells the user to reconnect.**
  google_sync._is_write_scope_denied treats a daily-quota refusal or a 403 on the read in the update path the same as a lost write scope. Check the error reason (insufficientPermissions / ACCESS_TOKEN_SCOPE_INSUFFICIENT) instead of excluding one reason.
  Shipped 2026-11-05: google_sync._is_write_scope_denied matches
  _SCOPE_DENIED_REASONS (insufficientPermissions,
  ACCESS_TOKEN_SCOPE_INSUFFICIENT). Spec
  docs/specs/2026-07-02-two-way-google-sync.md section 9 amended. Tests:
  test_a_403_without_a_scope_reason_is_not_lost_scope.
  **Layman:** Some Google refusals that have nothing to do with permissions are reported as 'reconnect'.
  Kind: fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0118] **Merge preview drops custom fields past the cap silently, and extras can push the merge over the cap.**
  Done: a merge whose contact would pass MAX_CUSTOM_FIELDS is refused
  with a plain message, never trimmed. The preview refuses a union over
  the cap; apply refuses a cf_count over it, and refuses when the extra
  emails and phones kept as fields push the total over. Seen failing
  first. Tests: TestMergeCustomFieldCap in tests/test_import_routes.py.
  The Google half (a loser's Google copy stays) moved to CL-0123.
  **Layman:** Merging contacts with many extra fields can quietly lose some, or be refused with a short message.
  Kind: fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0119] **Readability review 2026-10-31: close the frontend lane.**
  Closed: frontend lane findings and leads (see
  docs/reviews/review-readability-2026-10-31/closed-frontend.md).
  Queued: CL-0120, CL-0109.
  **Layman:** Tidy the web pages and their script so each rule lives in one place and the comments tell the truth.
  Kind: review-fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0120] **Back and ref are carried inconsistently between the detail, birthdays, duplicates and merge pages.**
  The star form on the detail page sends no ref, and toggle_favourite then redirects to the detail page without one, so Back falls to the plain list (adding ref as it stands would redirect to the list instead of the detail). Links from Birthdays and Duplicates carry no ref, and the detail route only recovers a /contacts referrer. The merge page's Cancel and breadcrumb always go to Duplicates. Needs a design choice: let toggle_favourite and the detail route distinguish a list ref from a return-to-detail. Found by the frontend lane of review-readability 2026-10-31.
  Done 2026-11-05. The outcome (Back returns where you came from) was
  clear; only the mechanism was open, so it was decided here. The detail
  star posts the detail page's own URL (with its ref) as ref; Birthdays
  and Duplicates links carry their page as ref; the merge page's Cancel,
  breadcrumb and refused applies follow the ref the merge started from.
  Seen failing first. Tests: tests/test_back_navigation.py. Favourites
  spec sections 4-5, merge spec 4.2 and DESIGN.md section 9 amended.
  **Layman:** After starring a contact, or coming from Birthdays or Duplicates, the Back button may not return to where you were.
  Kind: fix.
  Source: review-readability 2026-10-31.

- ✅ [CL-0121] **Replace the global sync-baseline hold with a per-contact pending-push marker.**
  While the baseline is held (a linked-contact update failed), contacts already pushed that run stay dirty, so the next sync may report a false "conflict (kept Google)" and re-apply Google's copy; a contact deleted on Google that run is unlinked and re-created. Also push_no_time (google_sync.py): an edit Google gave no timestamp for is not pushed and does not hold the baseline, so it is not retried. Likely remedy: a per-contact pending-push marker, which needs a migration and an amendment to two-way spec section 9, so it is not fixed now. Named in the Step 3 comment of google_sync.py.
  Done 2026-11-05: migration 011 adds sync_pending (contact_id, since).
  Step 2 marks a linked contact pending when its edit is left unpushed
  (failed update, no updateTime, scope 403 before its turn) and clears
  the mark once reconciled; get_dirty_linked returns pending contacts
  with their own baseline; Step 3 always advances last_synced_at.
  Seen failing first (the false conflict reproduced). Tests:
  TestPendingPushMarker in tests/test_two_way_sync.py; two baseline tests
  rewritten to the new rule. Two-way spec sections 4, 5, 7, 9 and INV-1
  amended (impl row, no reviewer). Not run against the live Google API.
  Cold review by the oneup session 2026-11-05 found no path that loses
  or overwrites data through the marker. Its three follow-ups are
  CL-0124 (edit during a sync), CL-0125 (permanent push error) and
  CL-0126 (no updateTime freezes the contact; waiting on the user).
  **Layman:** A failed Google push can cause one repeated false conflict message next sync; a per-contact marker would fix it.
  Kind: fix.
  Source: cold review of review-readability fixes 2026-10-31.

- ✅ [CL-0122] **Running from source on Windows has no time-zone data, and four tests assume Linux file permissions.**
  Measured on the Windows 10 test machine, Python 3.13, from tracked source.
  requirements.txt does not install `tzdata`, so five tests in
  tests/test_settings.py fail there; with `tzdata` installed they pass. Likely
  fix: a `tzdata; sys_platform == "win32"` line in requirements.txt, justified
  under DESIGN.md section 3. release.yml already installs it for the build.

  Four more fail by test design, since Windows does not apply these modes:
  TestConfigDirIsPrivate::test_create_app_locks_the_credentials_dir,
  TestEnsurePrivateDir::test_creates_dir_0700,
  TestEnsurePrivateDir::test_tightens_existing_loose_dir,
  TestWritePrivateText::test_writes_0600_and_tightens_an_existing_file.
  Decide whether to skip them on Windows. Open question for that work: on
  Windows these 0600/0700 calls do not restrict other accounts, so the secret
  key and Google token rely on the user folder's own permissions. Not fixed now:
  no Windows leg runs in CI, and the question needs a decision.
  Decided by the user 2026-11-05: add tzdata for win32 only, and skip
  the four permission tests on Windows with a reason.
  Done 2026-11-05: requirements.txt has `tzdata>=2026.6; sys_platform ==
  "win32"`, recorded in DESIGN.md section 3 as the user-approved budget
  exception, uncapped because its versions are dates. release.yml and
  wine-setup.sh no longer install it separately. The four tests carry a
  skipif on win32 with the reason. Checked here: the skip marks evaluate
  True only under win32, and pip on Linux skips tzdata. Not yet run on
  the Windows test machine.
  **Layman:** On Windows, a copy run from source rejects time zones such as Europe/London until an extra package is installed; the released Windows app is built with it.
  Kind: fix.
  Source: Windows test run 2026-10-31, after the review-readability fixes.

- ✅ [CL-0123] **Merging leaves the removed contacts' Google copies on Google.**
  merge_contacts deletes the losers locally and never calls Google,
  which matches the two-way sync spec's non-goal "No contact deletions
  pushed to Google" (INV-4). So a merge of Google-linked duplicates
  leaves the duplicates on Google, and a full re-sync can bring them
  back. Removing them on Google needs a spec amendment (section 15 lists
  deletions as future work).
  Decided by the user 2026-11-08: the merge page names the Google-linked
  contacts and says their Google copies stay. Deleting on Google is left
  to the deletions work (spec section 15), since it cannot be undone.
  Shipped 2026-11-08: merge_preview passes the Google-linked losers;
  merge.html names them in a merge-google-note card. Tests in
  tests/test_import_routes.py TestMerge.
  **Layman:** After you merge contacts that are also on Google, the extra copies stay in your Google account.
  Kind: fix.
  Source: split from CL-0118, 2026-11-05.

- ✅ [CL-0124] **An edit saved while a sync runs is never pushed to Google.**
  google_sync.py computes dirty_linked at Step 0 (models.get_dirty_linked,
  strict `e.edited_at > :prev`) but stamps last_synced_at with
  strftime('now') at Step 3. An edit saved between the two, or in Step 3's
  second, is in neither run's dirty set. Verified in the code 2026-11-05.
  Pre-existing; CL-0121 made the Step 3 advance unconditional, removing
  the old accidental rescue when the baseline was held. Likely fix: take
  the new baseline's timestamp at Step 0 and write that value at Step 3;
  then amend two-way spec section 5 Step 3. Write the red test first: an
  edit stamped after Step 0 must be dirty on the next sync.
  Shipped 2026-11-06. The item's suggested fix (Step 0's time as the new
  baseline) would count this sync's own push as a Google change and lose
  an edit made during that push. Instead: Step 0 snapshots under BEGIN
  IMMEDIATE and records `started`; Step 3 marks pending every linked
  contact edited at or after `started`, with since = the new baseline;
  the dirty query uses >=; Google's time is compared in whole seconds.
  Spec sections 4, 5, 7, 9 and INV-1 amended. Tests:
  TestEditDuringASync.
  **Layman:** If you edit a Google-linked contact while a sync is running, that edit may never reach Google, and a later Google change can overwrite it.
  Kind: fix.
  Source: oneup cold review of CL-0121, 2026-11-05.

- ✅ [CL-0125] **A pending contact that always fails to push stays pending forever.**
  google_sync.py _push_local_changes: a persistent per-contact error is
  logged, counted in skipped and marked pending again every run. Example:
  the contact was deleted on Google and its tombstone was never seen
  (token expired, full re-sync lists live contacts only), so get() 404s
  every run instead of re-creating it as INV-9's tombstone path would.
  Pre-existing (the old shared-baseline hold was worse). Recommended: on a
  404 from get(), treat the contact as tombstoned (unlink, so the next
  push re-creates it, as INV-9 does); keep retrying other errors. Needs a
  small amendment to two-way spec section 9. Also minor: a crash after
  _push_update commits but before clear_sync_pending commits leaves the
  mark, so the next run reports one false "conflict (kept Google)"; no
  data loss.
  Shipped 2026-11-06, the recommended option: a 404 while pushing a
  linked contact unlinks it and clears its pending mark, so the next
  sync re-creates it (INV-9); other errors stay pending. Spec section 9
  amended. Tests: TestContactGoneFromGoogle. Not done: the minor
  crash-window false "conflict (kept Google)" this item notes (no data
  loss).
  **Layman:** A contact Google keeps refusing is retried on every sync with no end, and the only sign is a skipped count.
  Kind: fix.
  Source: oneup cold review of CL-0121, 2026-11-05.

- ✅ [CL-0126] **A contact Google gives no edit time for is frozen in both directions.**
  Since CL-0121, google_sync.py marks such a contact pending
  (push_no_time += 1; leave_pending([row])). Pending contacts are skipped
  by the pull (INV-9), and Step 2 cannot push without a time, so the
  contact is frozen for as long as Google omits updateTime. Before
  CL-0121 the next pull imported Google's copy, losing the local edit.
  Only the push_no_time count shows it. Two-way spec section 7 says this
  should not happen but is not guaranteed.
  Decided by the user 2026-11-08: Google's copy wins after 3 pending
  syncs with no edit time, and the sync report names the contact so the
  edit can be redone. Needs a two-way sync spec section 7 amendment.
  Shipped 2026-11-08: migration 012 adds sync_no_time (cascades from
  sync_pending); on the third miss (google_sync.NO_TIME_GIVE_UP)
  Google's copy is applied and the name lands in
  SyncResult.no_time_google, shown in the sync flash. Spec §7/§8.1/§9
  amended. Tests in tests/test_two_way_sync.py.
  **Layman:** If Google never says when a contact was last changed, neither your edits nor Google's reach the other side for that contact.
  Kind: fix.
  Source: oneup cold review of CL-0121, 2026-11-05.

- 🚫 [CL-0128] **A crash just after a push can report one false conflict next sync.**
  google_sync.py _push_local_changes: _push_update commits the contact's
  new etag before clear_sync_pending commits. A crash between the two
  leaves the pending mark, so the next run judges the contact against its
  old `since`, sees our own push as a Google change and reports one
  "conflict (kept Google)". Google holds what we pushed, so no data is
  lost. Likely fix: clear the mark in the same transaction as
  _push_update's local write. Low priority.
  Dropped by the user 2026-11-08. The proposed fix closes only one of
  two windows: _push_local_changes sends the whole contact
  (_person_body_for_push is not a diff), so a crash after updateContact
  returns but before the local commit leaves the same stale pending mark
  and the same false "kept Google". Removing it fully needs a content
  comparison in §7. Nothing is lost either way (Google holds what we
  pushed), and both windows are a split second wide.
  **Layman:** If the app stops at an unlucky moment during a sync, the next sync may wrongly say it kept Google's copy of one contact; nothing is lost.
  Kind: fix.
  Source: oneup cold review of CL-0121, 2026-11-05 (split from CL-0125).

- ✅ [CL-0129] **Tests that run launcher.main() leave its SIGINT and SIGTERM handlers installed, so pytest ignores Ctrl-C.**
  launcher.main() installs _stop for SIGINT and SIGTERM, which calls
  server.shutdown(). The tests give it a fake server, so the handler
  does nothing and the pytest process keeps running. Seen 2026-11-15:
  after tests/test_packaging.py and tests/test_port.py, both signals
  still point at main.<locals>._stop. Fix: an autouse fixture in
  tests/conftest.py restores both handlers after each test.
  Shipped 2026-11-15. tests/conftest.py restores both handlers after
  each test. Proved by a probe before and after: _stop before, the
  defaults after.
  Release note: none (test fixture only).
  **Layman:** After certain tests run, pressing Ctrl-C no longer stops the test run.
  Kind: fix.
  Source: found-while-working CL-0127, 2026-11-15.

- ✅ [CL-0316] **A push can be refused without a word when the secret scan ends before reading its input.**
  The pre-push hook piped the pushed refs to the secret scan. A scan that ended
  without reading them broke the pipe, and pipefail made the hook exit 1 with no
  message. Seen once in the 3.14 leg of a gate on a loaded machine. Resolved
  (2026-12-22): the refs go in as a here-string.
  **Layman:** On a busy computer, sending code to GitHub could fail for no visible reason.
  Kind: fix.
  Source: in-session-2026-12-22 (gate failure).

- ✅ [CL-0317] **The Google Sync setup page leaves out steps that the README now has.**
  templates/sync.html, the Setup Required card, does not mention: choosing the
  Personal user type (or External plus a test user, whose sign-in Google ends
  after seven days), renaming the download to credentials.json, or the
  Windows and macOS folder. Fix: match the README's Google Contacts sync
  steps, or link to them.
  Resolved (2026-12-22): the page has the README's steps and shows the
  real folder.
  **Layman:** The app's own Google setup steps miss a few things, so connecting can fail or stop working after a week.
  Kind: fix.
  Source: in-session-2026-12-22 (README check).

- ✅ [CL-0326] **A birthday typed as words is deleted by the second Google sync.**
  google_sync._upsert_person deletes every standard field Google does not
  send back, though the push had left this one out as unreadable. Fix: keep a
  stored value the push could not have sent. Also check that a date is real
  before sending it: 1990-02-30 is sent today and probably refused.
  **Layman:** A birthday such as "5 May 1980" disappears after two syncs.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 1 — silent loss of what the user typed.

- ✅ [CL-0327] **Edits are overwritten after a first sync that stopped part-way.**
  With no last_synced_at, models.get_dirty_linked reports nothing, although
  pages of the first sync are already linked. The same happens after restoring
  a backup made before the first sync. Fix: with no baseline, treat every
  linked contact with an edited_at as edited.
  **Layman:** If the very first sync is cut off, the next one can undo changes you made in between.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 1 — silent loss of edits; needs an interrupted first sync.

- ✅ [CL-0328] **Editing a contact here can remove a phone, email or note just added on Google.**
  The push clears a Google value when the local field is empty
  (google_sync._merge_primary). The pull skips a contact edited here, so the
  field can be empty because Google's new value was never brought in. Fix: clear
  only a value this app has held.
  **Layman:** Add a phone number on your phone, edit the same contact here, and the number can vanish.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 1 — silent loss on both sides in ordinary use.

- ✅ [CL-0329] **One damaged photo makes every backup impossible to restore.**
  backup._add_photos stores any bytes; _unpack refuses the whole backup when a
  photo does not match its type or is too large. Fix: check while making the
  backup, and leave out and log a photo that fails.
  **Layman:** If one picture file is broken, the app makes backups that it then refuses to restore.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 1 — defeats the backups; not released yet.

- ✅ [CL-0330] **Two people in one import file who share an email or a name become one.**
  import_contact matches rows added earlier in the same import
  (routes/import_export._import_rows). The second person's phone and notes are
  dropped without a warning. Fix: match only contacts that were here before the
  import. Breaks import-merge INV-2.
  **Layman:** Importing a file with a couple who share an email address keeps only one of them.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 1 — silent loss on import.

- ✅ [CL-0331] **Import refuses a whole contact when one value is too long.**
  A Google note over 2000 characters exports, then models.import_contact
  refuses the row, name and phone included. Fix: keep the contact, shorten the
  value and warn.
  **Layman:** A contact with a very long note from Google cannot be imported again from your own export.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 2 — loses the contact, but says so.

- ✅ [CL-0332] **Tags should be the last CSV column.**
  routes/import_export.py writes Tags before Created.
  docs/standards/versioning-overrides.md fixes the column order. v1.3.0 has no
  Tags column. Fix: write Tags last and add it to that document.
  **Layman:** Spreadsheets and scripts that read the exported file by position would get the wrong column.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 1 — free before the next release, a breaking change after it.

- ✅ [CL-0333] **Edits to a contact that also has a Google profile may never reach Google.**
  Google refuses an update with more than one entry in names, birthdays or
  biographies. google_sync reads contacts without limiting the sources, so
  profile entries come back and are sent again. Fix: read contact entries only
  and send one entry for these fields.
  Fixed 2026-12-24 from Google's API description. Not yet seen on a real
  account.
  **Layman:** Changes to some contacts may be refused by Google every time.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 2 — documented by Google, not seen on a real account.

- ✅ [CL-0334] **Moving custom fields up or down is not saved.**
  models.get_custom_fields sorts by name. Rows are written in form order, so
  sorting by id keeps it.
  **Layman:** You can drag your own fields into order, but the order is forgotten when you save.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 2 — a visible control does nothing.

- ✅ [CL-0335] **A phone or email that came from Google can block saving the contact.**
  routes/contacts.py checks the form of a phone or email even when it is the
  stored value. A long stored value is already excused (CL-0115). Fix: excuse an
  unchanged one here too, in the merge as well.
  **Layman:** If Google gave a contact an unusual number such as *111#, you cannot save any change to it.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 2 — blocks every edit of such a contact.

- ✅ [CL-0336] **A merge can drop a "Phone 2" and the star.**
  Two contacts that each have a "Phone 2" or "Email 2" collide by name, and the
  one not picked is dropped (routes/merge.py). A favourite mark on a contact
  merged away is lost too. Fix: give the other value the next free number, and
  star the survivor if any of them was starred.
  **Layman:** Merging two copies of a person can lose an extra phone number and the star.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 2 — the page promises that no phone is lost.

- ✅ [CL-0337] **A sync does not say when a contact could not be brought in.**
  google_sync: a record that fails to import is only logged and the new sync
  token is still saved; a contact with no name is dropped without a word; a
  Google-wins result with nothing applied is reported as done. Fix: count and
  report them, keep the old token after a failure, and use the organisation,
  email or phone when there is no name (see CL-0198).
  **Layman:** The sync can report success although some contacts were skipped.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 2 — silent; the change is lost until it changes again.

- ✅ [CL-0338] **Connecting to Google again is not a clean start.**
  forget_google_account keeps the old sync token (the account-switch half is
  CL-0290), and authorising does not wait for a running sync, which can write the
  old account's names back. Fix: clear the token and refuse while a sync runs.
  Waiting-on: user (after signing in again, may contacts deleted only here come
  back?, 2026-12-24). Recommended: yes, it is the price of a clean start.
  Fixed 2026-12-24 as recommended; the question stays open. A contact in
  the trash does not come back.
  **Layman:** Signing in with another Google account can leave traces of the first one behind.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 2 — can confuse two accounts; Google's answer is untested.

- ✅ [CL-0339] **A form opened before a sync overwrites what the sync brought in.**
  The edit form and the merge page carry no version of the contact. Fix: post
  updated_at, and show the form again when the contact has changed since.
  **Layman:** If a sync runs while you have a contact open for editing, saving undoes what it changed.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 2 — silent loss on both sides; needs two tabs.

- ✅ [CL-0340] **Pages are hard to use zoomed in, by keyboard or in some themes.**
  static/style.css: the pinned search area can cover the list when zoomed or
  narrow; white button text has a contrast of 2.0 to 3.7 to 1 in five themes
  (4.5 is the usual minimum); faint text is lower still; tick boxes lose their
  focus outline; smooth scrolling ignores "reduce motion"; no menu on a narrow
  window without JavaScript. templates: active filters are not announced.
  **Layman:** Low contrast, hidden focus marks and a pinned bar that can cover the list.
  Kind: accessibility.
  Source: review-code-2026-12-23.
  Priority: 2 — accessibility, on every page.

- ✅ [CL-0341] **Small faults in the page script.**
  static/app.js: "n" leaves a half-filled form; the bulk bar is not shown for
  ticks the browser restores; the confirm box focuses the destructive button;
  shortcuts are dead on a tick box; removing a field drops the focus; dragging
  text drags the row; an emoji initial breaks. Templates: a mailto link is not
  encoded; a chosen photo is lost without a word when the form is refused; the
  email box refuses addresses the server takes; cards print badly.
  **Layman:** Keys and buttons that do the wrong thing in rare moments.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 3 — annoying, little is lost.

- ✅ [CL-0342] **Backups and restores: smaller faults.**
  backup.py: ids restart after restoring a never-used address book; a failure to
  delete "ready" reports nothing restored; Ctrl-C while finishing a restore drops
  "ready"; one locked photo on Windows fails a finished restore; a newer format is
  called damaged; a daily failure notice stays though a copy exists; the settings
  page can fail while a copy is pruned; a clock before 1980 gives an error page.
  db.py: a half set-up connection is reused; extended error codes are not
  recognised. The backups folder is missing until the first backup.
  **Layman:** Rare problems around making or restoring a backup.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 3 — each needs a rare failure.

- ✅ [CL-0343] **Import and export: smaller faults.**
  routes/import_export.py: the quote that guards against formulas is not removed
  on import; a file with very many columns exhausts memory. vcard.py: a colon in
  a quoted parameter splits the line wrongly; folded lines and CHARSET can be
  slow; a blank FN drops the card. importer.py: repeated labels cost quadratic
  time; a header with a line break is not remembered. models.py: a name keeps
  its line breaks.
  **Layman:** Some unusual import files are read wrongly or take very long.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 3 — odd files only.

- ✅ [CL-0344] **A thumbnail can show a contact's old photo.**
  photos.py writes a missing thumbnail without change_lock, so an upload or a
  restore at that moment is overwritten by the old picture. Fix: check under the
  lock that the original is unchanged.
  **Layman:** A new photo can keep its old small picture.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 3 — needs two requests at the same moment.

- ✅ [CL-0345] **Launcher and tray: smaller faults.**
  Two quick starts on Windows may both run; a reminder over 256 characters is
  lost on Windows; names are not escaped in Linux notifications; a browser
  started from the AppImage inherits its paths; GTK changes the language of
  dates; early warnings are lost in packaged builds; port 0 is accepted; macOS
  stop and signal handling; a request with an unknown Host gives 500.
  **Layman:** Rare problems when starting, stopping or showing the tray icon.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 3 — mostly Windows and macOS, not seen.

- ✅ [CL-0346] **Contact data: smaller faults.**
  phoneutil: 10111 becomes "+27 10111", which cannot be dialled. models.py: a cut
  tag can end in a space and its link finds nothing; a name starting with a
  sharp s is under no letter; a birth year in the future gives a negative age; an
  import of custom fields alone leaves updated_at; no cap on a duplicate group;
  an edit after the clock moves back is never sent.
  **Layman:** Small mistakes in phone numbers, tags, letters and ages.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 3 — small and visible.

- 📋 [CL-0347] **A photo you chose is replaced by Google's.**
  After an upload the next sync fetches Google's photo again
  (google_sync._store_person_photo, photos spec section 5).
  Waiting-on: user (keep a chosen photo until Google's changes?, 2026-12-24).
  Recommended: yes.
  Also from the review: when Google wins a conflict, the sync does not
  fetch the photo Google changed in the same edit; the next change there
  brings it. Settle it with this item.
  **Layman:** The app can swap your own picture for the one Google has.
  Kind: enhancement.
  Source: review-code-2026-12-23.
  Priority: 3 — the photos spec says so; a decision.

- 📋 [CL-0348] **An edit made during a sync can beat a newer one made on the phone.**
  mark_edited_during_sync dates such an edit from the end of the sync (CL-0124).
  Waiting-on: user (should the newer edit always win?, 2026-12-24).
  Recommended: yes, by comparing with the time Google returned for the contact.
  **Layman:** If you edit the same contact here and on your phone during one sync, the older edit can win.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 3 — needs two edits within minutes; a decision.

- ✅ [CL-0349] **Push phase: smaller faults.**
  google_sync: the Google-wins path reads and writes without the write lock; an
  answer under a new name is applied to the wrong contact; a new Google photo is
  missed when Google wins; a dropped copy's photo is removed without the photo
  lock; the sign-in window can report a timeout after success; disconnecting says
  nothing when Google did not confirm.
  **Layman:** Rare timing problems while changes are sent to Google.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 3 — narrow timing.

- ✅ [CL-0350] **Documents that no longer match the app.**
  DESIGN: live search, the browser-open thread, "never use f-strings in SQL".
  README: a contact deleted here can come back after a full list; managed runs
  log to stdout. About page: "Show on map" sends an address out. Specs:
  import-export (formula guard, Tags target), tags (sort in links), launchers
  (log rotation).
  **Layman:** Some help and design texts describe the app as it used to be.
  Kind: doc-fix.
  Source: review-code-2026-12-23.
  Priority: 4 — wording only.

- ✅ [CL-0351] **Review the build, packaging and CI files.**
  The lane's brief is ready but was not run, to save allowance. Files: run.sh,
  local-ci.sh, scripts/, .githooks/, .github/, packaging/, requirements, and
  pyproject.toml.
  Reviewed and fixed 2026-12-24. Left as it is: .claude/settings.json
  gives the test hook 60 seconds for the whole suite, so on a busy
  machine a failing test may go unreported. Waiting-on: user (raise that
  limit, or run fewer tests in the hook?, 2026-12-24). Recommended: run
  only the data tests there, since the push gate runs everything. Not
  checked: the release build itself, and macOS.
  **Layman:** One part of the project was not checked in the last review.
  Kind: investigate.
  Source: review-code-2026-12-23.
  Priority: 3 — the only part the 2026-12-23 review left out.

- 📋 [CL-0352] **Tray icon on Windows and macOS: faults that need those machines.**
  Left out of CL-0345, because nothing here can show them or prove a fix. Windows: Restart and Shut down end the process without removing the icon, which can stay until the pointer passes over it (server_control._run_after_delay). macOS: the icon is stopped from the server thread, which AppKit may not allow (tray.TrayStopper), and SIGTERM may wait for the next menu click (launcher._stop_on_signals). All systems: if pystray's own loop fails it returns as if the user had quit, so the server runs on with no icon and no page.
  **Layman:** Rare tray icon problems that can only be tested on Windows or a Mac.
  Kind: fix.
  Source: review-code-2026-12-23.
  Priority: 4.

- 📋 [CL-0353] **Several phones and emails: small faults in the Google sync.**
  Five low findings, none run: (1) a new phone region can leave one number twice on a contact, and a push sends both (models.rebuild_phone_keys does not drop repeats). (2) The pending mark for an unsent extra is dated from the start of the sync, so a Google change that its list did not show yet can be undone; date it from the pulled copy. (3) replaced_values outlives an accepted push, so a value removed here and added again at Google can be removed again. (4) A new number with no label, typed in place of a removed one, takes the old label at Google. (5) A contact already edited here at the upgrade may not get its other Google numbers until it next changes there. (2), (3) and (4) change the spec: CL-0299 section 4.7 and the two-way sync spec section 6.1.
  **Layman:** Rare cases where an extra number gets a wrong label, comes twice, or is removed at Google again.
  Kind: fix.
  Source: cold-review-2026-12-24 (CL-0299).
  Priority: 4.

- 📋 [CL-0354] **Several phones and emails: small faults on the edit form.**
  Three low findings, none run: (1) a contact over the limit through Google cannot have one value corrected, since the new value counts as an extra one; allow a save that does not raise the count. (2) A custom field named "Phone 2" or "Email 2" hides a changed second value in the message about a contact changed meanwhile (routes/contacts.py, _changed_meanwhile). (3) A form sent with a missing or unreadable count field drops every extra without a word; refuse it instead. The app's own page never sends one.
  **Layman:** Rare cases on the edit page, such as correcting one number of a contact that has more than 21.
  Kind: fix.
  Source: cold-review-2026-12-24 (CL-0299).
  Priority: 4.

## Efficiency & Refactoring

Performance and code-health opportunities surfaced during the 2026-06-30 review.
None are urgent — the app already meets the DESIGN.md efficiency targets — but
they reduce duplication and query count.

- ✅ [CL-0016] **Extract a shared phone-format/region helper.**
  _format_phone is duplicated in routes/contacts.py (format_phone) and google_sync.py (_format_phone) with the same DEFAULT_REGION='ZA'. Extract one helper (e.g. a phoneutil module) and call it from both; ties in with making the region a user setting (CL-0006).
  **Layman:** Remove duplicated phone-number code so there's one place to maintain it.
  Kind: refactor.
  Source: in-session-2026-06-30 suggested.
  Resolved (2026-07-01): shared phoneutil.format_phone(raw, region) extracted; duplication in routes/contacts.py and google_sync.py removed.

- ✅ [CL-0017] **Consolidate the contact-list page's aggregate queries.**
  contact_list runs count_contacts + list_contacts (which also counts) + get_letter_counts + a type-breakdown query on every load. list_contacts already returns a total that the route discards (recomputes via count_contacts). Reuse it, and fold the type breakdown into fewer round-trips. Minor — SQLite is fast for one user.
  **Layman:** Make the main list page do a little less database work per load.
  Kind: perf.
  Source: in-session-2026-06-30 suggested.
  Resolved (2026-07-01): contact_list now reuses the total from list_contacts (page-clamp folded into list_contacts) instead of a separate count_contacts call, and the type breakdown moved into a get_type_counts model helper — 5 aggregate queries down to 4 per list load. Letter/type counts left as separate readable queries (UNION micro-opt not worth it on a single-user localhost DB). 101 tests green.

- ✅ [CL-0018] **Extract a custom-field-name validation helper.**
  The field_name validation loop is now duplicated at the top of create_contact and update_contact in models.py. Extract a small _validate_field_names(custom_fields) helper once a third call-site appears (Rule of Three); noted now so it isn't forgotten.
  **Layman:** Tidy a small bit of repeated validation code.
  Kind: refactor.
  Source: in-session-2026-06-30 suggested.
  Resolved (2026-06-30): extracted _validate_custom_field_names() in models.py during the audit fix-pass; it validates format and rejects case-insensitive duplicates, called by both create_contact and update_contact.

- ✅ [CL-0031] **Avoid the per-request COUNT(*) for the nav badge.**
  _inject_globals runs SELECT COUNT(*) FROM contacts on every request, including error pages. The contact-list route already computes total; compute the badge count only where it is shown, or cache it per request.
  **Layman:** Stop recounting every contact on every page load just to fill in the little number badge.
  Kind: perf.
  Source: in-session-2026-07-01.
  Resolved (2026-07-01): nav-badge count cached on g via contact_count(); unfiltered list route pre-seeds g.contact_count = total, so the list page no longer issues a second COUNT(*). Badge still shows the full count on filtered pages.

- ✅ [CL-0034] **Add cache headers to the contact-photo route so browsers cache avatars.**
  send_from_directory in routes/contacts.py photo() sets no max_age, so browsers revalidate each avatar on every navigation. Pass max_age (e.g. 1 day) and rely on the existing ETag/Last-Modified for conditional revalidation. Small, self-contained perf win on photo-heavy list pages.
  **Layman:** Right now the browser re-downloads every contact photo on each page. Telling it to keep photos cached makes list pages load instantly after the first visit.
  Kind: perf.
  Source: in-session-2026-07-02.
  Resolved (2026-07-02): photo() passes max_age=86400 to send_from_directory; ETag/Last-Modified still enable conditional revalidation. Test test_photo_response_is_cacheable asserts max-age=86400.

- ✅ [CL-0035] **Generate downscaled photo thumbnails instead of serving full-size uploads.**
  List/detail avatars display at ~40-96px but the full upload is served. Generate a thumbnail (e.g. 128px) on save and serve that for list/detail; keep the original for download. User has lifted the no-C-extension dependency ban for this: Pillow may be added. NOTE: requires updating DESIGN.md §3 dependency budget (currently bans non-stdlib C-extension deps and caps at <8 direct pip packages) and CLAUDE.md convention. Spec/cold-eyes before implementing.
  **Layman:** A 4 MB photo is currently sent in full even though it shows as a tiny circle. Making small thumbnail copies means the list page sends kilobytes, not megabytes.
  Kind: perf.
  Source: in-session-2026-07-02.
  Resolved (2026-07-04): 256 px thumbnails via Pillow 12.3.0. Spec docs/specs/2026-07-04-photo-thumbnails-design.md passed /cold-eyes to convergence (10 loops; loop 8 caught a track-latest violation — pinned >=12.0,<13.0). photos.generate_thumbnail + _write_thumbnail (eager on save, atomic write) + avatar_filename (lazy self-heal + full-size fallback); serve route serves the thumbnail. Original kept on disk. DESIGN.md §3 (Pillow authorised, 7 runtime deps), §6 File-uploads row, and the 2026-07-01 spec updated. 21 new tests; 345 total green; ruff+mypy clean. Filed CL-0044 for the pre-existing stale §14 pip-install budget.

- ✅ [CL-0036] **Split routes/contacts.py (696 lines) into contacts + import/export + merge modules.**
  routes/contacts.py exceeds the DESIGN §14 file-size cap. Extract CSV/vCard import+export routes and the merge_preview/merge_apply routes into their own blueprints/modules. Pure structural refactor; the test suite (229 tests) locks behaviour.
  **Layman:** One file currently handles contacts, CSV/vCard import-export, and merging all at once. Splitting it into focused files makes each part easier to find and change. No behaviour change.
  Kind: refactor.
  Source: in-session-2026-07-02.
  Resolved (2026-07-03): split into routes/contacts.py (core CRUD + list/detail/photo), routes/import_export.py (CSV+vCard import/export), and routes/merge.py — all attached to the same 'contacts' blueprint, so every endpoint name and URL is unchanged. 276 tests + ruff + mypy all green (zero behaviour change). Correction: the "exceeds the §14 file-size cap" premise was inaccurate — §14 is a ~100 KB *total* soft budget across shipped .py, not a per-file cap (contacts.py was ~24 KB / 716 lines), so this was a readability split, not a cap violation.

- ✅ [CL-0127] **Run the local gate's three Python legs at the same time.**
  local-gate.md section 9, test-parallelism row. local-ci.sh runs
  scripts/gate.sh for each of CI_PYTHONS in turn. One pytest leg measured
  21 s warm and 51 s cold on 2026-11-06 (.ci-venvs/py3.13); the cold time
  is first-import reads from the spinning /mnt/Games disk, not test waits.
  Plan: time a full local-ci.sh first; confirm the legs share no state
  (.pytest_cache, .ruff_cache, tmp paths); run each leg in the background
  with its own log, print the logs in order, keep the failure count and
  the unobtainable-Python-fails rule; time it again and record both. If
  parallel reads on the spinning disk gain little, record that as measured
  and not worth it. No pytest-xdist: a new dependency DESIGN.md section 3
  would need justified, for little gain on a 21 s leg.
  Shipped 2026-11-15. local-ci.sh runs each leg in the background with
  its own log, printed in matrix order; each leg has its own mypy, ruff
  and pytest caches under .ci-venvs/. Measured full local-ci.sh: 96.7 s
  one after another; 39.6 s side by side with empty caches, 25.0 s and
  18.2 s warm. A break in the 3.14 leg alone still fails the run and
  records no pass. Stopping the run stops every leg (needs CL-0129).
  Release note: none (local CI speed only).
  **Layman:** The check before each push tests three Python versions one after another; running them side by side could make pushes quicker.
  Kind: perf.
  Source: claude-config CI-tuning request, 2026-11-05.

## Shipped
