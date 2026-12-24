# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security

- **Other websites can no longer reach the app.** (CL-0130, CL-0131)
  A web page could trick the browser into treating it as the app (DNS
  rebinding) and then read or change contacts. The app now answers only to
  `127.0.0.1` and `localhost`, and refuses any change that the browser says
  came from somewhere else. Its cookie now has its own name, so other
  programs on the computer no longer share or overwrite it. You may need to
  reload an open page once after updating.

- **Other websites cannot tell which contacts have photos.** (CL-0132)

- **Your contacts file is private to you.** (CL-0133)
  When run from source, the database file could be read by other accounts on
  the same computer. It is now made readable by you only, each time the app
  starts.

- **The photo library is updated to Pillow 13.** (CL-0134)
  Pillow, the library that reads your photos, had known security holes that
  version 13 closes. The app was blocked from using it, and now requires it.

- **A booby-trapped picture can no longer use up memory.** (CL-0135)
  A small image file can claim to be enormous. Saving it as a contact photo
  made the app use hundreds of MB of memory to shrink it. Such a picture is
  now refused before it is read; the photo is still saved and shown full-size.

- **Running from source keeps its libraries up to date.** (CL-0136)
  `run.sh` used to keep any old library that still met the minimum version,
  so security fixes in the web server and other libraries never arrived. It
  now updates them on the first start of each day. Starting offline still works.

- **Developer tools updated to fix known holes.** (CL-0137)
  The code-checking tools used only by developers had a critical and a
  moderate security advisory. Nothing in the app itself changes.

- **Google key files and exported contacts can't be committed by accident.**
  (CL-0138) Google's downloaded key file, extra database files, and exported
  `.vcf` and `.csv` contact files are now ignored by git.

- **Exported CSV files are safe in more spreadsheets.** (CL-0139, CL-0140)
  Every field in a CSV export is now in quotes. A spreadsheet set to split
  on semicolons could otherwise run part of a contact's name as a formula.

- **Google sign-in listens on the computer's own address.** (CL-0141)
  The short-lived helper that receives Google's reply now uses `127.0.0.1`
  instead of the name `localhost`, which another program could claim.

### Added

- **Several phones and emails for each contact, with labels.** (CL-0299)
  Add as many as you need and call each one Mobile, Work or anything you like.
  Search, duplicates, import, export, merging and Google sync use all of them.
  Old "Phone 2" and "Email 2" fields become proper extra numbers and emails, and
  the next sync sends them to Google. That sync also reads your whole Google list
  again, so a contact you deleted here but not at Google can come back, unless it
  is still in the trash.

- **A trash for deleted contacts.** (CL-0300)
  A contact you delete, lose in a merge, or delete in Google now waits 30
  days on a new **Trash** page. Restoring it brings back its photo, tags and
  star. A Google sync does not bring back a contact you put in the trash.

- **Automatic backups, and a button to restore them.** (CL-0301)
  Once a day, when you use the app, it saves a copy of your contacts and
  photos on this computer. A new **Backup** tab under Settings lists the
  copies, makes one on demand and restores one. What you had before a restore
  is saved first, so you can undo it.

- **A birthday reminder when the app starts.** (CL-0307)
  The tray icon shows whose birthday is today or tomorrow. Choose how many
  days ahead, or turn it off, under Settings, Dates & Time.

- **Tag, star or export many contacts at once.** (CL-0303)
  Tick some contacts and the bar at the bottom can now add or remove a tag,
  star or unstar them, and save just those contacts as a vCard file.

- **Copy the email addresses of the contacts you ticked.** (CL-0309)
  Paste them into your mail program to write to a whole group. The app says
  how many of the contacts have no email address.

- **See an address on a map.** (CL-0308)
  A contact's address now has a **Show on map** link, which opens
  OpenStreetMap. The address is sent there only when you click the link.

- **Tags are kept when you export and import.** (CL-0302)
  A CSV export has a new Tags column, and a contacts file (.vcf) carries tags
  the standard way, so other apps can read them. Importing adds the tags to
  those a contact already has.

- **Export one contact, or only the ones you are looking at.** (CL-0304)
  A contact's page has a Download vCard button. The contact list has an Export
  vCard button beside Export CSV, and both now follow your search and filters.
  Clear the filters to export everyone.

- **Birthdays in your calendar app.** (CL-0306)
  The Birthdays page can download every birthday as a calendar file (.ics) of
  yearly all-day events. A calendar app on the same computer can also subscribe
  to the address of that button. Online calendars cannot, because the app
  answers only on your own computer.

### Changed

- **The Windows and Mac downloads are built with Python 3.15.** (CL-0214)
  They were built with 3.12. Python is built into the download, so there is
  nothing for you to install.

- **Importing a large file is much faster.** (CL-0220)
  The app saved after every contact. It now saves 500 at a time.

- **Starting from source is about two seconds faster.** (CL-0222)
  `run.sh` checked for library updates every time. It now checks on the first
  start of each day, and whenever the app's own list of libraries changes.

- **Syncing many new or edited contacts takes far fewer trips to Google.** (CL-0221)
  The app sent one request per contact. It now sends up to 200 contacts in one.

- **Card view appears faster with many contacts.** (CL-0223)
  The browser worked out the whole page again for every card. It now measures
  all the cards first, then places them.

- **The Google Sync page has the full setup steps.** (CL-0317)
  It now says which kind of Google app to choose, and shows where the key file
  goes on your own computer.

### Fixed

- **Renaming a contact sends only the new name to Google.** (CL-0197)
  The old first name and surname went along with it, and could have won.

- **Starting from source after a system update.** (CL-0351)
  `run.sh` rebuilds its Python environment after the system moves to a newer
  Python, instead of failing to start. Starting the app twice while it is being
  set up, or losing power then, no longer leaves it broken, and a Python older
  than 3.12 is named as the problem.

- **Starting, restarting and the tray icon.** (CL-0345)
  Two quick starts on Windows no longer run two copies. The restart page waits
  until the app answers. Dates keep AM and PM on a desktop in another language,
  long birthday reminders are shown, and a browser opened from the AppImage no
  longer depends on it. A server started by another program no longer offers to
  restart or stop itself.

- **Smaller faults in syncing and photos.** (CL-0344, CL-0349)
  A new photo no longer keeps its old small picture. An edit saved while a
  sync settles the same contact is kept, disconnecting says when Google did not
  confirm it, and signing in no longer waits for the browser to close.

- **Importing keeps long notes.** (CL-0331)
  A contact with a note or a value longer than the form allows, as Google can
  send, was refused whole when you imported your own export. It is now kept.

- **Unusual import files are read correctly.** (CL-0343)
  A file exported as CSV comes back without the quotes the export adds to text
  starting with `=`, `@` or `-`. vCards with quoted settings or a blank full
  name are read, and very odd files no longer take minutes.

- **Short numbers such as 10111 stay as you typed them.** (CL-0346)
  They were given a country code, which cannot be dialled. A mistyped birth year
  no longer shows a negative age, and an edit made after the computer's clock
  went back is still sent to Google.

- **Backups cope with rare failures.** (CL-0342)
  A locked file no longer makes a finished restore look failed, a backup from a
  newer version says so instead of "damaged", and a failure notice goes once
  there is a copy. The `backups` folder is there from the first start.

- **Small faults in the pages are gone.** (CL-0341)
  Pressing `n` no longer leaves a half-filled form, holding Enter no longer
  confirms a deletion, shortcuts work after ticking a box, selecting text in a
  custom field no longer drags it, and cards print in order. A refused form says
  that the photo must be chosen again.

- **Text is easier to read in every theme.** (CL-0340)
  Buttons, links, faint text and the coloured initials now have the contrast
  that is usually recommended. Tick boxes show clearly when the keyboard is on
  them, the pinned search area no longer covers the list when you zoom in, and
  a screen reader says which filters are on.

- **A birthday typed in words is no longer deleted by a sync.** (CL-0326)
  Google cannot hold a birthday such as "5 May 1980", and the second sync
  removed it here too.

- **Edits are safe after a first sync that was cut off.** (CL-0327)
  The next sync used to replace them with Google's copy. The newer of the two
  is now kept.

- **A number just added on Google is no longer removed there.** (CL-0328)
  If you edited the same contact here before the next sync, its new phone,
  email or note vanished from Google.

- **Edits to people with a public Google profile should now reach Google.** (CL-0333)
  Google refuses a change that repeats the profile's own name, birthday or
  note, and the app sent those back.

- **A sync says when it could not bring a contact in, and tries again.** (CL-0337)
  It used to report success, and the change was lost until the contact changed
  again. A Google contact without a name was left out without a word; it now
  gets its organization, email or phone as its name.

- **Connecting to Google again starts cleanly.** (CL-0338)
  The next sync reads your whole Google address book, and you cannot connect
  while a sync is running.

- **An open form no longer undoes what a sync just changed.** (CL-0339)
  If a contact changes while you are editing or merging it, the app shows what
  changed and asks before it saves.

- **Moving custom fields up or down is saved.** (CL-0334)
  They were always shown in alphabetical order. Exports use your order too.

- **An unusual phone or email from Google no longer blocks saving.** (CL-0335)
  A contact with a number such as *111# could not be edited or merged.

- **A merge keeps every phone, every email and the star.** (CL-0336)
  Two contacts that each had a "Phone 2" lost one of them.

- **People who share an email address stay apart when imported.** (CL-0330)
  The second person in the file was added to the first, and their phone and
  notes were dropped. The same happened to two people with the same name.

- **Contact cards have an outline on all four sides.** (CL-0106)
  In card view and in a narrow window, the left edge had no line until you
  pointed at the card.

- **Edits to contacts already on Google are sent to Google.** (CL-0318)
  The app never asked Google when a contact last changed, so it held every such
  edit back. Edits still waiting are sent on the next sync.

- **An edit saved while a sync runs is no longer lost.** (CL-0322)
  If Google's list also had a change to that contact, or said it was deleted,
  Google's version replaced your edit. Your edit is now kept, and the next
  sync sends it to Google.

- **A dropped connection no longer creates contacts twice.** (CL-0314)
  If Google's reply was lost while the app was adding your new contacts there,
  the next sync added them again. It now finds and links the copies Google made.
  Those contacts may wait ten minutes before they are sent again.

- **A contact that Google renames internally keeps its tags and star.** (CL-0323)
  Google can give a contact a new internal ID. The app then added it a second
  time, without its tags and star, and could delete the first one.

- **Contacts you delete in Google go to the trash here too.** (CL-0320)
  Google's list of changes can leave a deletion out. The app now asks Google
  about a contact that should have been listed, and moves it to the trash only if
  Google says it does not exist. The report says how many were moved. The
  first sync after updating reads your whole Google list once. A contact you
  deleted only here, and still have in Google, comes back.

- **The Google sync report stays on screen until you close it.** (CL-0319)
  It used to fade after six seconds.

- **Error and warning messages stay on screen until you close them.** (CL-0321)
  They used to fade after six seconds, on every page but Google Sync.

- **The contacts page is smaller.** (CL-0224)
  Each star carried a hidden form of its own; the stars now share one.

- **The contacts list always marks the column it is sorted by.** (CL-0225)
  A link with an unknown sort order or direction showed no arrow, or the wrong one.

- **A malformed form token now gives "Forbidden", not an error page.** (CL-0142)

- **Google sign-in opens the browser in the Linux download.** (CL-0143)
  The downloaded Linux app could fail to open the Google sign-in page, so
  connecting to Google just timed out. It now opens the page the same way it
  opens the app itself.

- **Medium-sized spreadsheets import again.** (CL-0144)
  A CSV file between about 500 KB and the 1 MB limit showed its preview, then
  failed on Import. Anything over a limit now gets a readable page.

- **Importing no longer merges two people who share a name.** (CL-0145)
  A row with a valid email address that no contact has is now added as a new
  contact. Rows with no usable email address are still matched by name.

- **Importing can't overfill a contact.** (CL-0146)
  An import could take a contact past 50 custom fields, after which it could
  not be saved. The extra fields are now left out, and the summary says so.

- **Imported emails and phone numbers follow the same rules as typed ones.**
  (CL-0147) Phone numbers are formatted. An email or phone number the app would
  refuse goes in an extra field such as "Email 2". The summary says so, or says
  it was not saved if the contact has no free field for it.

- **"Company" with a capital C is imported as a company.** (CL-0148)
  The summary also lists any contact type it did not recognise.

- **Clicking Import twice no longer creates people twice.** (CL-0149)

- **No more false "card had no usable name" warning.** (CL-0150)
  A long note in a contacts file could be mistaken for a skipped contact.

- **Phone numbers from newer contact files import properly.** (CL-0151)
  They arrived with "tel:" in front, which the app then refused to save. An
  extension number is kept in its own field.

- **Contacts files with unusual text settings no longer crash the import.**
  (CL-0152)

- **Company names from contacts files read properly.** (CL-0153)
  A company with a department showed as "Acme;Sales". It now reads
  "Acme, Sales".

- **Searching for a phone number finds the person.** (CL-0154)
  A whole number is found with or without spaces. Your own country's numbers
  are also found with or without the country code.

- **A very long search no longer shows an error page.** (CL-0155)

- **Accented names match in capitals or small letters.** (CL-0156)
  Search, duplicate warnings and importing now treat "élodie" and "Élodie" as
  the same name. This updates the contacts file, so an older version of the app
  can no longer save contacts in it.

- **Importing a wide row keeps every field that fits.** (CL-0291)
  Fields the contact already had were counted against the limit of 50.

- **A contacts file that was cut short says so.** (CL-0292)
  The last person was skipped with a message blaming their name.

- **Contacts with a very long Google field can be edited again.** (CL-0157)
  Saving one showed an error page. A long value you leave alone is now kept,
  and a new one over the limit gets a message on the form.

- **A note that fits the limit is no longer refused.** (CL-0158)
  Each line break was counted twice, in the form and when importing.

- **Contacts with a very long Google name, note or field can be merged.**
  (CL-0159)

- **Impossible contact numbers no longer show an error page.** (CL-0160,
  CL-0161) Delete, merge and contact addresses now refuse them cleanly.

- **Merging says which tags will be lost.** (CL-0162)
  A contact can have 50 tags. The merge page now names the ones that do not
  fit, so you can choose which to keep.

- **"A contact with this name already exists" is no longer shown in red.**
  (CL-0163) The contact was saved, so the note now has its own warning colour.

- **Photo problems no longer lose or mix up pictures.** (CL-0164, CL-0165, CL-0166)
  A photo file that cannot be deleted no longer shows an error page after a
  merge or delete that worked. If the small version of a new photo cannot be
  saved, the new photo is shown full-size instead of the old picture. If a new
  photo of another type cannot be recorded, the contact keeps its old one.

- **Starting the app twice at the same moment works.** (CL-0167)
  On a new contacts file, one of the two copies could crash while starting.

- **A failed phone region change is undone.** (CL-0168)
  Before, the new region was kept but duplicate-number warnings stayed wrong.

- **A full disk or a crash no longer wipes the Google sign-in.** (CL-0169)

- **A blank `CONTACT_LIST_DB` setting uses the normal contacts file.** (CL-0170)
  Before, every contact you added vanished.

- **Pressing Sync twice no longer copies contacts on Google.** (CL-0171)
  A second sync is refused while one is running.

- **A company you add stays a company after a sync.** (CL-0172)
  It used to come back from Google as a person.

- **Deleting a contact while a sync runs no longer brings it back.** (CL-0173)
  It could also make the sync fail.

- **Deleting a contact the last sync sent to Google no longer brings it back.** (CL-0295)
  Google reports the app's own changes back at the next sync, which added the
  contact again. The contact itself stays on Google, as before, so a later
  change to it there can still bring it back.

- **Changing a photo while a sync runs no longer loses it.** (CL-0294)
  A sync fetching the same person's photo could replace yours or remove its
  file. Your change now wins.

- **A very slow photo download no longer holds up a sync.** (CL-0174)

- **The report after a very large sync always appears.** (CL-0175)
  It now names the first ten affected contacts and counts the rest.

- **On Windows, the page opens if the tray icon breaks while starting.** (CL-0177)
  Before, the app ran with no icon and no way to reach it.

- **A port taken at the last moment is written to the log.** (CL-0178)
  Before, the downloaded app closed without saying why.

- **A start by a process manager never opens a browser.** (CL-0179)
  It did when the app was already running.

- **A failed update no longer stops the app starting from source.** (CL-0180)
  `run.sh` keeps the old Python environment until the new one is ready.

- **"Élite" and "élite" are one tag.** (CL-0293)
  Tags that differed only in the case of an accented letter were kept apart.
  Any you already have are joined the next time the app starts, under the older
  spelling.

- **On Linux, the page opens if the tray icon cannot be drawn.** (CL-0296)
  Before, for example with a full temporary folder, the app ran with nothing on
  screen to reach it.

- **Editing a contact no longer squashes a multi-line address.** (CL-0186)
  Custom fields lost their line breaks when a contact was saved, and the next
  Google sync sent the squashed version. The value box now keeps them.

- **Select all and sorting work in card view and in a narrow window.** (CL-0187)
  Both were hidden there. So was Select group on the Duplicates page.

- **Notes and addresses show their line breaks on the contact page.** (CL-0188)

- **Photos no longer sit on a light grey box in dark themes.** (CL-0189)

- **Unticking a contact on the Duplicates page unticks it everywhere.** (CL-0190)
  A contact listed in two groups has two boxes. The other one stayed ticked,
  so the contact could still be merged or deleted.

- **Settings shows you the value it cannot save.** (CL-0191)
  With a wrong "Contacts per page" on a tab you were not looking at, Save
  seemed to do nothing. The tab now opens at that box.

- **"Recently viewed" drops deleted contacts and follows new names.** (CL-0192)

- **Keyboard fixes.** (CL-0193, CL-0194, CL-0195, CL-0196)
  Escape no longer hides the list of things to correct on a form. Moving a
  custom field keeps your place. Tab stays inside a confirmation box. Clicking
  a Settings tab lets the arrow keys move between tabs.

## [1.3.0] - 2026-12-12

**Theme:** An About page, and steadier Google sync

### Added

- **An About page.** (CL-0103)
  A new **About** link in the menu shows the version, the licence and a link
  to the code. It also says plainly that Contact List is an independent app,
  not made by, affiliated with or endorsed by Google. The Google Sync page and
  the README say the same.

### Fixed

- **The tray icon closes when the server stops.** (CL-0108)
  Stopping the app from outside (Ctrl-C, or a shutdown signal) used to leave
  the icon up and the app still running. A server crash also left the icon
  in front of nothing. Both now close the icon and end the app, and a crash
  exits with an error code.

- **Merging never quietly drops custom fields.** (CL-0118)
  A contact holds at most 50 custom fields. When merged contacts had more
  between them, the merge dropped the extras without a word, or failed with a
  short "Could not merge". It now stops and says how many fields the merge
  would make, so you can remove some first.

- **The merge page says which contacts stay on Google.** (CL-0123)
  Merging deletes the removed contacts here, never on Google. The merge page
  now names each removed contact that has a Google copy, and says to delete
  it in Google Contacts if you don't want it there.

- **A contact Google never dates no longer stops syncing.** (CL-0126)
  When Google gives no edit time for a contact you changed, the app cannot
  tell whose copy is newer, so it waits. Waiting used to last for ever, and
  that contact synced in neither direction. Now, on the third sync, Google's
  copy is kept and the sync message names the contact, so you can redo your
  edit.

- **A CSV row with an email but no name gets the email as its name.** (CL-0112)
  It used to create a contact with a blank name.

- **A very long name or note from Google no longer blocks editing.** (CL-0115)
  Google can send values longer than the app's limits. Editing such a contact
  used to be refused until you shortened them. Now the long value is kept as
  it is, and you can change the contact's other fields.

- **Time zones work when running from source on Windows.** (CL-0122)
  The time-zone data Windows lacks is now installed with the app's other
  requirements. The released Windows app already had it.

- **Back returns to where you came from.** (CL-0120)
  After starring a contact on its page, Back no longer resets to the plain
  list. From Birthdays or Duplicates, Back returns there. Cancelling or
  failing a merge returns to the page you started it from.

- **A contact deleted on Google is no longer retried forever.** (CL-0125)
  If the app missed the deletion, every sync failed to update that contact
  and only counted it as skipped. Now the next sync adds it back to Google
  with your edits, as it already did when it saw the deletion.

- **An edit saved while a sync is running now reaches Google.** (CL-0124)
  Before, such an edit could be skipped by that sync and by every later one,
  and a later change on Google could then overwrite it. The next sync now
  sends it.

- **One failed Google push no longer upsets the next sync.** (CL-0121)
  When a contact's changes couldn't reach Google, the next sync could report
  false "conflict (kept Google)" results for contacts that had synced fine,
  and could re-create a contact you had deleted on Google. Now only the
  contact that failed is retried. An edit Google gave no edit time for is
  retried too, instead of being dropped.

- **A Google sync that stops part-way now says what it had already done.** (CL-0116)
  The error message adds, for example, "Before it stopped: 12 imported from Google, 3 created on Google."

- **Only a missing Google permission tells you to reconnect.** (CL-0117)
  A daily limit, or a refusal for one contact, used to show "reconnect" too. Those contacts are now counted as skipped.

- **The Contacts list keeps your sort order when you page, pick a letter or a tag, or search, and a bulk delete returns to the filtered list (CL-0119).**

- **A contact whose name starts with an accented letter now gets the neutral avatar colour on every page (CL-0119).**

- **Selecting duplicates counts each contact once in the selection bar; Enter opens a contact from the keyboard on the list; Clear and unticking reset the group tick box (CL-0119).**

- **A form's error list stays on screen while you fix the form instead of vanishing after six seconds; Add Field greys out at the limit instead of opening a confirmation dialog; the Merge and Birthdays pages no longer promise more than they do (CL-0119).**

- **Disconnect now revokes the Google grant.** (CL-0114)
  It called a method that does not exist, so the grant stayed live at Google while the app said it was disconnected.

- **A failed Google push of an edited contact is retried on the next sync.** (CL-0114)
  The sync baseline moved forward even when an edited, already-linked contact failed to push, hiding the edit from later syncs. It is now held back only for that case; a new contact Google refuses to create no longer holds it, and a first sync always sets it.

- **A Google pull no longer skips a contact that has a local field named Birthday, Address or Organization in other letter case.** (CL-0113)

- **The import summary counts every refused row, in CSV as in vCard, and names it.** (CL-0114)
  The count is now labelled Skipped.

- **A photo that cannot be resized no longer breaks the page.** (CL-0111)
  A full disk or read-only photo folder, or a replacement photo that cannot be read, no longer shows an error page or an old picture: the full-size photo is shown instead.

- **vCard import keeps a repeated custom field.** (CL-0111)
  A card that repeats a custom-field label now keeps every value as Label, Label 2, and so on, as the CSV import already did.

- **The app starts on a computer whose default text encoding is not UTF-8.** (CL-0111)
  The database set-up files are now read as UTF-8.

- **The Windows build no longer fails at start-up when saving its secret key; the CSRF check now covers every unsafe request method.** (CL-0107)

- **Ticking several contacts no longer unticks the first.** (CL-0102)
  The "selected" bar used to appear above the list on the first tick and
  push every row down, so a quick second click landed on the first box
  again. The bar now floats at the bottom of the window, and ticking a
  box moves nothing.
- **The back-to-top button stays hidden until you scroll down.** (CL-0104)
  It used to show on every page, even at the very top.
- **Dropdown menus now show their arrow.** (CL-0105)
  The app's own security settings blocked the arrow image, so dropdowns
  looked like plain text boxes.

## [1.2.2] - 2026-10-02

**Theme:** Tidy-ups after 1.2.0, with a working Linux build

### Fixed

- **The Linux download builds again.** (CL-0098)
  A tool the Linux build fetches changed upstream, so the 1.2.1 build
  failed and 1.2.1 was never published. The build now fetches a fixed
  version of that tool. 1.2.2 includes [everything listed under
  1.2.1](https://github.com/milnet01/contact-list/blob/main/CHANGELOG.md#121---2026-10-02).

## [1.2.1] - 2026-10-02

**Theme:** Tidy-ups after 1.2.0

### Fixed

Tagged but never published: the Linux build failed. These changes ship in 1.2.2.

- **The README says what the CSV export holds.** (CL-0094)
  It said "everything". The CSV file holds the main fields; custom fields go
  out in the vCard export, and tags are not exported.

- **CSV import remembers your choice for each column, even when two share a heading.** (CL-0097)
  With two columns both called "Email", the app kept one choice for both the
  next time you imported the same layout. Choices saved before this change
  still load.

- **Exported vCards now give other apps a separate first and last name.** (CL-0093)
  A person's whole name went into the surname field, so phones and mail apps
  that sort by surname filed "Amara Okafor" under A. The last word is now the
  surname and the rest the first name. Re-importing into Contact List is
  unchanged, since it reads the full name.

- **Screen readers now name the custom-field boxes on the contact form.** (CL-0092)
  The field-name and value boxes had only hint text, and the Remove button said
  just "Remove". The drag handle, which only a mouse can use, is now hidden
  from screen readers; the Move up and Move down buttons do the same job.

- **The breadcrumb at the top of a page sits together again instead of stretching across the page** (CL-0089)

- **The "0 selected" bar on the contact list is hidden until you tick a contact** (CL-0090)

## [1.2.0] - 2026-09-28

**Theme:** vCards other apps can read, and a sturdier app

### Added

- **vCard import reads birthdays, addresses and organizations from other apps' files, and decodes the quoted-printable text many phone exports use** (CL-0075)

- **`LWSM_MANAGED=1` runs without the system-tray icon** (CL-0056)
  Headless, logging to stdout as normal. A presentation hint only — it
  affects nothing but whether the icon appears.

- **`PORT` environment variable for an external process manager** (CL-0056)
  Precedence is `PORT` → `CONTACT_LIST_PORT` → 5002. `PORT` must be an
  integer in 1024–65535; an invalid value is a startup error naming the
  value and a non-zero exit, never a silent fall back to another port.
  Unset or empty means "not supplied" and changes nothing. Every path
  that binds now prints `Listening on http://127.0.0.1:<port>` to stdout.

### Changed

- **Google sync no longer downloads a contact's photo again when it hasn't changed** (CL-0088)

- **vCard export writes birthdays, addresses and organizations as the standard fields other contact apps read** (CL-0075)
  Files exported by earlier versions still import.

- **google-auth-httplib2 is capped at its current minor (0.4.x), so an untested breaking release can no longer install silently** (CL-0082)

- **Deleting many contacts at once is now one save instead of one per contact, and is capped at 10,000** (CL-0068)

- **CSV and vCard exports now stream to the browser instead of building the whole file in memory** (CL-0067)
  The vCard export also loads every contact's custom fields in one
  database query instead of one query per contact.

- **The contact list no longer re-derives its index keys on every render** (CL-0066)
  The alpha-nav counts and the letter filter grouped on a Python callback SQLite cannot index, and duplicate detection re-parsed every stored phone number in Python. Both keys are now computed once when a contact is saved and held in a new indexed `contact_lookup` table, so each is an index lookup. Query plans confirm it: the counts, the letter filter, the phone lookup and the phone grouping all now use an index where every one of them previously scanned the whole table.

- **Replaced an email index nothing could use, and dropped one nothing reads** (CL-0066)
  `idx_contacts_email` indexed the raw column while every lookup wrapped it in `LOWER()`, so it cost a write on every save and served no query; it is now an index on the `LOWER(email)` expression, which the duplicate scan does use. `idx_contacts_phone` had one remaining reader, and this change removed it, so that index is gone too.

- **Starting the app no longer opens a browser tab; the tray icon is the way in** (CL-0060)
  A start whose tray icon appears now opens nothing. Two cases still open the page: launching a second copy while one is already running, and a start where the tray could not appear at all (a desktop with no system tray) — without that fallback the app would be running with no icon, no tab and no visible address.

- **A busy port that `PORT` named explicitly is now a failure, not a hand-off** (CL-0056)
  When `PORT` names a port and something already holds it, the launcher
  exits non-zero and opens no browser instead of handing off to the
  existing instance. Without `PORT` the hand-off is unchanged.

### Fixed

- **Exported vCards now fold long lines and give company cards the name field strict readers require** (CL-0075)

- **Screen readers now hear the import and merge controls' names, the current sort order, and how many contacts are selected** (CL-0084)
  Keyboard shortcuts also no longer fire when Ctrl, Alt or Cmd is held.

- **A form that fails to save keeps what you typed: an invalid custom field stays on the page, and a ticked "Remove photo" stays ticked** (CL-0079)

- **Merging contacts now checks the email and formats the phone number the same way the contact form does** (CL-0079)

- **The birthdays page shows dates in the format you chose in Settings** (CL-0079)

- **On the duplicates page, card view lays out every group, not just the first** (CL-0079)

- **A delete confirmation can no longer be skipped by clicking the same button twice** (CL-0079)

- **Restart relaunches the app from the right place in the downloadable builds** (CL-0063)
  The Linux download relaunched itself from a temporary folder that disappears as the old copy closes, so Restart most likely just closed the app, and at best brought back the old version after an update. It now relaunches the AppImage file itself. Every packaged build also starts the new copy as a clean, independent program. Not yet tried on a real AppImage build.

- **Restart can no longer leave the app closed if the new copy starts too quickly** (CL-0054)
  A relaunched copy that started before the old one had let go of its network port decided the app was already running and quit, so nothing was left open. The relaunched copy now waits up to five seconds for the old one to finish.

- **A contact deleted on Google no longer lingers here pointing at nothing** (CL-0070)
  If you had edited a contact here and it was deleted on Google before the next sync, the sync skipped the deletion and Google never sent it again. The contact stayed here, still linked to a Google contact that no longer existed. Now your edited copy is kept and put back on Google in the same sync. A contact you had not edited is removed here, as before.

- **A network hiccup no longer asks you to reconnect to Google** (CL-0070)
  When the app couldn't reach Google to renew its sign-in, it treated that as a lost connection, so a brief outage sent you to reconnect. Now the Sync page stays as it is and a sync says "Couldn't reach Google. Check your connection and try again." You are asked to reconnect only when Google has actually refused the sign-in.

- **Google sync rides out rate limits instead of skipping contacts** (CL-0070)
  When Google said "too many requests", every contact after that point was skipped. That is most likely on the first two-way sync, which uploads every contact that exists only here. Each call to Google now waits and retries, taking longer between attempts. A rate limit that outlasts the retries is no longer reported as a lost permission that needs reconnecting.

- **Photo downloads no longer lock the database during a sync** (CL-0070)
  Each page of contacts downloaded its photos while holding the database's write lock, so a slow photo server kept every other save waiting. Photos are now fetched after the page is saved. Each download also has a total time limit, so a server sending bytes very slowly cannot stall the sync.

- **Clearing a contact field now reaches Google instead of coming back** (CL-0064)
  Emptying an email, phone or note on a synced contact used to be dropped from the push, so Google kept its copy and the next sync put it back. The clear is now sent, and any additional values Google holds for that field are left alone. Deliberately limited to those three: for a name, birthday, address or company organization an empty local value does not reliably mean you cleared it, and pushing one would delete something you never touched.

- **Screen readers now announce what a confirmation dialog is asking** (CL-0073)
  Every destructive action uses one confirmation dialog, and it announced only "Confirm, button" without reading the question. It is now a proper dialog: the message is its name, focus returns to whatever opened it, Tab stays inside it, and keyboard shortcuts no longer fire underneath it — pressing "n" at a delete prompt used to navigate away and leave the dialog hanging.

- **The duplicates and birthdays pages bound their results and say when they are truncated** (CL-0066)
  Both returned every match, against the documented rule that all list endpoints bound their output. Each now shows at most 200 and says so when there is more, rather than presenting a partial list as if it were complete.

- **Changing the phone region now re-derives every contact's stored phone key** (CL-0066)
  The E.164 form used to match duplicates depends on the phone-region setting. Without this, changing that setting would leave every stored key derived under the old region and duplicate detection would quietly stop matching numbers typed in local form.

- **Google Sync works in the downloadable app** (CL-0080)
  Opening the Google Sync page in a packaged build showed an error page
  instead of the page. A library the sync code needs was never included in
  the bundle, so the feature could not work there at all — while running
  from source was unaffected, which is why no test caught it. Found by
  launching a real build and opening the page.

- **Imported files can no longer store oversized contact fields** (CL-0068)
  Name, email, phone, notes and custom-field values are now length-checked
  where the data is written rather than only in the browser, so an imported
  CSV or vCard gets the same limits the contact form shows. The
  fifty-custom-field limit applies to imports too; it previously applied
  only to the form.

- **Replacing a contact photo no longer risks losing the old one** (CL-0071)
  The previous photo was deleted before the new one was written, so a
  failure in between left the contact with no photo at all and a broken
  avatar. The new photo is now put in place first.

- **Two copies of the app starting at once agree on one session key** (CL-0069)
  On a first run they could each generate a different key, and the loser
  rejected every form submission. An unreadable key file also stopped the
  app starting with no message anywhere; it now logs and creates a new one.

- **A photo that cannot be saved no longer looks like the contact failed to save** (CL-0079)
  A full disk raised an error page after the contact had already been
  stored, so the user could not tell it had worked. It now says the contact
  was saved and the photo was not.

- **Back-to-top and the sticky filter bar work on every page** (CL-0048)
  Both were stranded behind an early return that fires on every page
  except the contact form, so the button never appeared where it was
  useful and the filter bar fell back to a fixed offset. The scroll to top
  now also respects a reduced-motion preference.

- **The system-tray icon now appears on Windows and macOS**
  The appindicator backend was pinned on every platform, not just Linux.
  pystray imports the named backend unconditionally and does not fall back,
  and that backend needs a Linux-only library — so the tray failed to start
  on Windows and macOS, and the app then opened a browser tab on every
  launch as its no-tray fallback. Both platforms now select their own
  native backend, as the design document always said they would.

- **Multi-line notes survive a vCard export and re-import**
  Notes typed on more than one line were exported with a raw carriage
  return, which acted as an end-of-line marker when the file was read back
  — so everything after the first line was lost. This also closes a way for
  imported contact data to inject extra entries into an exported file.

- **Emails and phone numbers with custom labels now import from Google and Apple exports**
  Both write those entries with a group prefix on the property name, which
  the parser did not recognise, so exactly the labelled emails and phone
  numbers were dropped without a word.

- **A vCard import that skips contacts now says so**
  Contacts the importer refused were counted as neither imported nor
  skipped, so a file where most records failed still reported an
  unqualified success. The summary now reports the skipped count and the
  reason for each, as the CSV import already did.

- **Dates and the timezone setting work in the Windows build**
  Windows ships no system timezone database, so the frozen build had none:
  the Settings timezone list rendered empty, saving a timezone always
  failed, and every date in the app fell back to a raw machine-readable
  timestamp. The database is now bundled into the Windows build.

- **The delete confirmation counts contacts, not checkboxes**
  On the duplicates page a contact can appear in more than one group, so
  "delete 5 selected" could precede a delete of three.

- **Ctrl-C stops the server instead of hanging it**
  The server ran on a thread nothing shut down outside the tray's Quit, so
  interrupting a run from the terminal printed an error and then hung,
  still serving, until the process was killed.

- **Google sync no longer discards its own last-sync time when recovering**
  When Google retired a sync token the recovery cleared the whole sync
  record rather than just the token. If the restarted sync then failed
  part-way, the next run could not tell which contacts had local edits
  pending and let Google's copy overwrite them.

- **Pushing a contact to Google preserves birthday entries it does not manage**
  The birthday was the one field written as a wholesale replacement rather
  than an in-place update, so anything else Google held there was
  discarded on every push.

- **A Google sync that fails for want of permission now says so**
  A refused write was counted as an ordinary per-contact skip, so a token
  that had lost its write permission reported every contact as skipped
  with no hint that reconnecting was the fix.

- **System-tray icon now appears when running from source or from a self-built AppImage, not only in CI-built releases** (CL-0057)
  The GI/AppIndicator stack was installed only in the release workflow, so ./run.sh and a local packaging/build-linux.sh both produced a tray-less app — the latter exiting 0 while logging "Hidden import 'gi.repository.DBus' not found". run.sh now builds its venv with --system-site-packages (rebuilding an existing venv once, since the flag is fixed at creation), and build-linux.sh refuses to build under an interpreter that cannot load the GI typelibs rather than silently shipping without a tray. Linux from-source users need a few distro packages — see the README.

- **A non-numeric `CONTACT_LIST_PORT` no longer crashes at startup** (CL-0056)
  It warned nowhere and raised an unhandled `ValueError` while importing
  `config`; it now logs a warning and uses 5002. Its accepted range is
  unchanged.

### Security

- **A custom-field name ending in a line break is now rejected, so it can no longer break a line in an exported vCard** (CL-0065)

- **The folder holding your Google credentials is now always private to you, and a too-short SECRET_KEY is ignored** (CL-0069)
  A SECRET_KEY under 32 characters no longer signs your sessions; the
  app warns and uses its saved key instead.

- **A Google photo download can no longer be redirected to another host** (CL-0070)
  The sync only fetches photos from Google's photo servers, but it checked that only for the first address. A redirect from there to any other address, including one on your own machine, was followed. Every redirect is now checked the same way, and one leading anywhere else stops the download.

- **Search terms are no longer written to the log file, and contact pages are not cached** (CL-0072)
  The request log recorded full URLs, and a contact search puts what you
  typed in the URL — so names, numbers and note text were being written to
  a log file on disk. Contact pages now also set no-store, so they do not
  remain in the browser cache. Contact photos keep their one-day cache.

- **The one third-party release action is pinned to a commit, not a moving tag**
  It runs in the job that holds write access to the repository, and a tag
  can be moved by someone outside GitHub. The GitHub-owned actions stay on
  major tags so they keep receiving fixes.

- **Exported CSV no longer lets contact data run as a spreadsheet formula**
  A contact field beginning with a formula character executed when the
  export was opened in a spreadsheet. Such fields are now neutralised.
  International phone numbers are unaffected.

- **Disconnecting from Google now revokes the token at Google**
  Disconnecting deleted the local copy only, leaving the grant active on
  the Google account — so any surviving copy of the token file still had
  full access to contacts after the user had disconnected.

## [1.1.0] - 2026-07-12

### Added

- **System-tray icon with an Open / Restart / Quit menu (CL-0052).**
  A small icon appears near your clock (Windows, macOS, and Linux). Right-click
  it to open the app in your browser, restart it, or quit — no need to keep the
  browser tab open. Where a desktop has no system tray, the app runs without the
  icon, exactly as before.

## [1.0.0] - 2026-07-12

### Added

First public release. Bundles the full feature set built to date into
self-contained one-file downloads for Linux, Windows, and macOS.

- **Core contact manager — the foundation.**
  Contact CRUD for individuals and companies (name, email, phone, notes),
  user-defined custom fields per contact (EAV model, no schema changes),
  search with type/letter filtering, sorting and pagination, duplicate
  detection and review, and CSV export. Security-hardened throughout:
  parameterized SQL, CSRF tokens on state-changing forms, Jinja2
  autoescaping, a strict Content-Security-Policy, and localhost-only binding.

- **Standalone one-file launchers for Linux, Windows, and macOS.** (CL-0049)
  Download a single file per OS from the GitHub Releases page and run it —
  no Python or dependencies to install. Built automatically by GitHub Actions.

- **Restart and Shutdown server buttons on the Settings page.** (CL-0046)
  For when the app is launched from the desktop icon with no terminal:
  Restart reloads the server with fresh code, Shutdown stops it. Both are
  localhost-only, CSRF-gated, and confirm before acting.

- **Tags / labels for contacts, with filter-by-tag** (CL-0037)
  Group contacts under free-text labels (e.g. "family", "work", "gym"), typed as a comma-separated list on the contact form and shown as chips on the detail page. A filter bar on the contact list narrows to contacts carrying all selected tags (AND). Tags are created on first use and removed when their last contact drops them; merging contacts keeps the union of their tags. No new dependency.

- **Favourite / pinned contacts (CL-0039).** Star a contact to pin it to the top of the list. (CL-0039)
  Star the people you contact most and they pin to the top of the contact list (favourites first, then your chosen sort). A star toggle sits on each list row and on the contact page. Favourites are stored locally and never synced to Google.

- **Honest “Last edited” timestamp.** A per-contact last-edit time that only moves when you edit a contact (never when a Google sync refreshes it), shown on the contact page and as a hint in the list; the footer shows the last Google sync time on every page. (CL-0033)

- **Two-way Google sync (CL-0033).** Google Sync now also pushes your changes back: local edits to synced contacts, and brand-new local contacts become new Google contacts. Conflicts (both sides changed since the last sync) resolve by newest edit, with a fresh-etag safety check; multi-valued emails/phones on Google are preserved. Deletions are not pushed. Requires the read-write `contacts` scope — a previously-connected read-only account is detected and prompted to reconnect. (CL-0033)

- **Upcoming Birthdays view** — a new page listing contacts whose birthday falls within the next N days (default 30, `?days=` to widen), month-aware with leap-day handling and the age they'll turn. (CL-0038)

- **Contact photos/avatars (CL-0026)**
  Contacts can now have a real photo instead of the coloured initial. Photos are pulled from Google on sync (real photos only, not the grey placeholder) and can be uploaded by hand on the Add/Edit page. They're stored privately on your machine and served by the app itself, so the strict security policy is unchanged and photos work offline. Uploads are checked to be genuine JPEG/PNG/GIF/WebP images under 4 MB.

- **Search now covers notes and custom field values, not just name/email/phone (CL-0025)**
  The contact search box now also looks inside each contact's notes and
  custom field values, so a word that only appears in a note or a custom
  field will still find the contact. Field values are matched, not field
  names, so merge-created fields like "Phone 2" don't cause spurious hits.

- **Merge action on the Duplicates page** (CL-0024)
  Select two or more contacts, choose the winning value per field, and
  combine them into one with no data lost.

- **vCard (.vcf) import and export** (CL-0023)
  Reads vCard 3.0/4.0 files and exports all contacts as one .vcf. Custom
  fields round-trip losslessly; no new dependency (hand-rolled parser).

- **CSV import with a column-mapping screen that remembers your choices** (CL-0022)
  Upload a CSV, match its columns to contact fields (auto-guessed and
  remembered per header layout), and import. Existing contacts are filled
  in additively — blank fields only, never overwritten; extra emails/phones
  become custom fields.

- **Continuous-integration workflow and shared tool configuration.**
  A GitHub Actions workflow runs ruff, mypy, and the full test suite on
  Python 3.12 and 3.13 for every push and pull request, so regressions are
  caught automatically. A new pyproject.toml centralises the linter,
  type-checker, and pytest settings so local and CI runs use identical
  configuration. (CL-0029, CL-0030)

- **Settings page for per-user preferences**
  A new /settings page lets you customise the app and have it remembered
  server-side (in the database) across devices: timezone and date format for
  how timestamps display, theme (light/dark/colour schemes, now applied without
  a flash), layout (compact/roomy and list/card views), default phone region,
  contacts-per-page, default sort column/direction, and the default type for new
  contacts. Phone formatting was unified into a single shared helper that uses
  your chosen region (CL-0001 through CL-0007, CL-0016).

- **Project docs and tooling: README, ROADMAP, CHANGELOG, a project-level CLAUDE.md, an MIT LICENSE, and an Ants .ants/project.json layout declaration.**

### Changed

- **Consistent look across every page, and tabs on the Settings page.** (CL-0047)
  Every page now follows one construction standard: a shared page-header,
  the same "card" panels (the contact add/edit form now matches Settings),
  uniform form fields and buttons. The Settings page groups its sections
  into tabs. Documented in DESIGN.md §10.1.

- **Contact photos are now served as 256 px thumbnails for avatars, not the full-size upload (CL-0035).**
  List and detail avatars display at ~35–56 px but were being sent the entire
  upload (up to 4 MiB). A downscaled 256 px thumbnail is now generated on save
  (via Pillow) and served instead, cutting a typical avatar from megabytes to
  ~20–40 KB. The full-size original is kept on disk unchanged. Photos saved before
  this change get a thumbnail generated lazily on first view. Adds Pillow as a
  runtime dependency (the no-C-extension rule was lifted for this; DESIGN.md §3).

- **Contact photos are now browser-cacheable** — the avatar route sends a one-day `Cache-Control` max-age (ETag/Last-Modified still allow revalidation), so list pages no longer re-download every photo on each navigation. (CL-0034)

- **Cache the nav-badge contact count per request; the unfiltered contact-list page no longer runs a second `COUNT(*)`.** (CL-0031)

- **Card view now uses masonry packing (CSS multi-column) with a two-tone alternation so adjacent cards are easier to tell apart.**

- **Card view now flows multiple contacts per row as a responsive grid, instead of one full-width card per row.**

- **Settings page polish: section headings no longer punch through the fieldset border (rendered as full-width header + divider), fields stack one per row, and number inputs pick up the shared full-width input styling.**

- **Version-tracked, upgrade-safe database migrations**
  Migrations are recorded and run exactly once, and the custom-field uniqueness migration cleans pre-existing duplicates before applying so it can't abort startup on an older database. Invalid contact types now fail with a clear error. Requires Python 3.12+. CL-0008, CL-0015, CL-0019.

- **Smarter duplicate detection and alphabetical navigation**
  Duplicate detection matches phone numbers regardless of how they're formatted, and the A-Z navigation folds accented initials onto their base letter (e.g. Élodie under E). CL-0013, CL-0014.

- **More reliable Google Contacts sync**
  Expired sync tokens are detected by error status rather than message text; contacts with an organization and no personal name import as companies; and if a sync fails partway, the contacts already imported are kept instead of discarded. CL-0009, CL-0010, CL-0020.

- **Contact-list page does one fewer database query per load**
  The main list page reused the row total it already had instead of counting
  the same rows twice, and its contact-type tally moved into the data layer
  alongside the other lookups. Same output, a little less work per page load
  (CL-0017).

- **Bump phonenumbers pin to >=9.0,<10.0 to match the current major**
  The declared pin (>=8.13,<9.0) lagged the installed/current major
  (9.0.26). The API the app uses (parse, format_number, is_valid_number,
  NumberParseException, SUPPORTED_REGIONS) is stable across 8.x->9.x, so no
  caller changes were needed; the full test suite (67 tests) passes on 9.0.26.
  Updated requirements.txt and the DESIGN.md dependency block in lockstep.

- **Tests use pytest tmp_path for all filesystem paths instead of hardcoded /tmp directories.**

- **Enforce custom-field-name validation (format and case-insensitive duplicates) in the data layer, not only in the route.**

### Removed

- **Removed the unused count_contacts() model helper; every caller uses list_contacts's returned total (CL-0017).**

### Fixed

- **Google Sync no longer 500s when a synced contact has a photo.** (CL-0045)
  The photo data-access helpers committed the transaction mid-way through
  the per-contact sync savepoint, destroying it, so the sync loop crashed
  with "no such savepoint: person". The helpers now leave committing to
  their caller, matching every other data-access helper.

- **Show the list "Clear" button when filtering by a starting letter** (CL-0043)
  The toolbar Clear guard omitted the `letter` filter, so a letter-only (alpha-nav) or letter+tag view offered no one-click way back to the full list. It now matches the empty-state guard.

- **Duplicates scan page now normalizes phone numbers to E.164 before comparing, so the same number typed differently is caught — matching the add-contact warning.** (CL-0027)

- **Recently-viewed widget builds DOM nodes via createElement/textContent instead of innerHTML, removing an XSS surface from contact names.**

- **Alpha index: bucket non-ASCII initials consistently so a letter's count always matches its filtered results.**

- **Data layer: wrap contact create/update/delete in a transaction so a failed write rolls back cleanly instead of leaving a half-applied change for the next commit to flush.**

- **Google sync: count only contacts actually imported (deletes and no-name records no longer inflate the total); store only complete birthdays instead of fabricating Jan 1 or a '????' year.**

- **Google sync: reset pagination state on an expired-sync-token retry, and never overwrite a captured sync token with None on a later page.**

- **Google sync: isolate each contact in its own SAVEPOINT so one malformed record no longer aborts or rolls back the whole import.**

### Security

- **Set `SESSION_COOKIE_SAMESITE = 'Lax'` as browser-enforced defence-in-depth on top of the CSRF token.** (CL-0028)

- **Tightened local security hardening**
  Locked the Google-credentials folder to 0700, bound the dev server to the literal 127.0.0.1, and removed 'unsafe-inline' from the page security policy's style-src (inline styles moved into the stylesheet). CL-0011, CL-0021, CL-0012.

- **Stop surfacing raw Google API error text to the user on sync failure; log it server-side and show a generic message.**

- **Create the Google OAuth token file with 0600 permissions atomically, closing the brief world-readable window between write and chmod.**

- **Harden redirect-target validation against the `/\` backslash and control-character open-redirect/header-splitting variants.**

- **Persist the Flask secret key under the config dir so signed sessions and CSRF tokens survive restarts and multiple workers (was regenerated per process).**
