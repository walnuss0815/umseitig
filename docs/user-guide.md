# Umseitig user guide

This guide is for family members who scan, check and send out photos with Umseitig. It assumes an editor account that an admin made for you. Everything that needs admin rights (users, export targets, AI settings) is not covered here.

Umseitig is a workbench, not an archive: photos come in from the scanner, you check and complete them, and they leave again as JPEG files with their date, description and tags written into the file.

How to read this guide:

- A button, tab or field is written in bold with its English label first and the German label in parentheses, for example **Start listening (Zuhören starten)**. Use the label of the language you chose.
- Keys are written like <kbd>Esc</kbd>. Keys only work when no text field is in use.
- The sidebar on the left has the main screens: **Photos (Fotos)**, **Albums (Alben)**, **Tags (Schlagwörter)**, **Places (Orte)**, **Review (Prüfen)** (editors, with the number of photos waiting), **Import (Import)**, **Exports (Exporte)**, **Duplicates (Duplikate)**, **Trash (Papierkorb)** and **Settings (Einstellungen)**. On a phone the bar at the bottom shows **Photos (Fotos)**, **Albums (Alben)**, **Review (Prüfen)** and **More (Mehr)** with the rest. Your name at the top opens the user menu (**User menu (Benutzermenü)**) with **Settings (Einstellungen)** and **Log out (Abmelden)**.
- To change your language or the light and dark look, open **Settings (Einstellungen)** and use **Language (Sprache)** and **Theme (Design)**.

The way of one envelope, in short:

1. Set up the scanner once ([Scanner settings](#scanner-settings)).
2. Start listening, scan the envelope and the photos, stop ([Scan an envelope](#scan-an-envelope)).
3. Fix pairing warnings in the import check ([Import check](#import-check)).
4. Complete dates, places and tags ([Photos and dates](#photos-and-dates), [Albums and tags](#albums-and-tags)).
5. Go through the suggestions of the AI ([Review AI suggestions](#review-ai-suggestions)).
6. Send the album to a folder or to Immich ([Export](#export), [Send to Immich](#send-to-immich)).

## Scanner settings

These settings are for the Epson ES-580W. Set them once. The names differ a little between the scanner's panel and the Epson software (Epson ScanSmart); where this guide gives no exact name, look for the setting that is described.

| Setting | Value | Why |
|---|---|---|
| Sides | Both sides | The back is read for text and kept with the photo. |
| Resolution | 600 dpi | Enough detail for handwriting and for a good crop. |
| Colour | Colour | Colour photos stay colour. |
| File format | JPEG, one file per side | Umseitig pairs single-page files by scan order. The front comes first, then its back. |
| Image quality (the JPEG quality or compression setting) | **The highest setting** | The scanner is often set to its strongest compression (JPEG quality about 10). Fine detail and pencil writing get lost, and the AI reads worse. Raise it before you scan. |
| Size detection | On | The scanner cuts the scan to the size of the print. |
| Automatic rotation | Off | Every back must keep the orientation of its front. |
| Skip Blank Pages | Off | The scanner may take a back with little on it for blank and skip it. A skipped back shifts all following pairs. A blank back is kept and marked as blank. |

Put every photo into its own carrier sheet. Photos fed directly can be damaged.

The scanner saves its files into the import folder of the server, usually the folder with your user name, for example `import/anna/`. Ask your admin where your scanner saves.

Umseitig cuts and straightens the scans itself. If it is not sure (for example a white back on a light background), the photo shows up under **Needs crop check (Zuschnitt prüfen)** in the photo filters, and you fix the crop in the photo editor ([Rotate and crop](#rotate-and-crop)).

## Scan an envelope

An envelope (or any group of photos that belong together) becomes an album.

1. Open **Import (Import)**. Under **Scan (Scannen)** you see **Start listening (Zuhören starten)**.
2. Under **Existing album (Vorhandenes Album)** keep **New album (Neues Album)** and type the name in **New album name (Name des neuen Albums)**, for example the text on the envelope. To add forgotten photos to an album that exists, choose it instead.
3. Leave **Pairing mode (Zuordnung von Vorder- und Rückseiten)** on **Scan order (Scan-Reihenfolge)**: single-page files alternate front, back, front, back within one load. **Two pages per file (Zwei Seiten pro Datei)** is only for scanners that save the front and back of a photo in one file. **Fronts only (Nur Vorderseiten)** is for photos without backs.
4. If you scan the envelope or a cover sheet first, tick **The first file is an envelope (Die erste Datei ist ein Umschlag)**. It is stored with the album as its picture and is not a photo.
5. Press **Start listening (Zuhören starten)**. The session screen opens and says **Listening (Hört zu)**.
6. Scan. First the envelope, if you have one, then the photos. A load is what you put into the scanner at once, about 10 carrier sheets. When you take a pause of about a minute between two loads, Umseitig starts a new load.
7. Watch the screen while you scan. Every scan appears as a pair of front and back, and **Photos (Fotos)** shows the running count. If the count does not match the photos on your table, find out now, while they are still there.
8. When the last load is in, press **Stop (Stopp)**. The state changes to **Stopping, importing the last files (Wird beendet, letzte Dateien werden importiert)** and then either to **Closed (Abgeschlossen)** or to **Waiting for the import check (Wartet auf die Importprüfung)**.

Good to know:

- If no new file arrives for 30 minutes, a question appears: **Still scanning? (Noch am Scannen?)**. Choose **Keep listening (Weiter zuhören)** to go on or **Stop listening (Zuhören beenden)**. Do not forget to stop at the end: scans that arrive after you finished would go into this album.
- A session survives a restart of the server. Scans that arrived meanwhile are added to it.
- Files that were already in the folder before you pressed start, and files without a session, become photos without an album.
- A file is imported a few seconds after it stops changing, so a scan appears with a short delay.
- A file that cannot be imported (a damaged file, a password-protected PDF) is listed under **Files that could not be imported (Dateien, die nicht importiert werden konnten)**.
- **Open sessions (Offene Sitzungen)** on the Import page lists sessions that are still open, also those of other people.

## Import check

Umseitig warns when pairing may be wrong. A warning keeps the photos of that session hidden until it is resolved, so a wrong pair never lands in the library unnoticed. A session without warnings goes straight to the library.

When a session is **Waiting for the import check (Wartet auf die Importprüfung)**, press **Import check (Importprüfung)** on the session screen, or open **Import (Import)** and the tab **Check (Prüfen)**. The tab shows how many cards need a look. Photos that need a look are marked **Needs a look (Bitte ansehen)**.

Warnings you can get:

- A load has an odd number of images. The last one is a back without a front.
- A front looks blank, or a back looks like a photo.
- A file could not be imported, so the pairs after it may be shifted.
- A file with two pages has an odd number of pages.

Each card has buttons. Choose by what you see:

| Action | When to use it | Effect |
|---|---|---|
| **Swap (Tauschen)** | You see the back where the front should be. | Front and back change places. |
| **Shift from here (Ab hier verschieben)** | One image is missing or one too many in the middle of a load, so every following pair is off by one. | The image and all following images of the load move by one position. See the example below. Only for the pairing mode **Scan order (Scan-Reihenfolge)**. |
| **No back (Keine Rückseite)** | The photo has no back, and the next image belongs to another photo. | The front stands alone, and the freed image can be used elsewhere. |
| **Attach back (Rückseite zuordnen)** | An image is shown as a waiting back, and you know which photo it belongs to. | You choose the photo, and the back is attached. |
| **Discard (Verwerfen)** | An image does not belong in the library, for example a scan of a carrier sheet by mistake. | After a question, the image goes to the trash. A photo's back, if it has one, becomes a waiting back. |
| **Add back (Rückseite hinzufügen)** | You forgot to scan a back, or the back is on your phone. | Pick a file or take a picture with your phone ([Upload from a phone](#upload-from-a-phone)). |

Example: you forgot to scan the back of one photo. From that photo on, every front is paired with the wrong back, and the cards from there on are marked **Needs a look (Bitte ansehen)**. Find the first wrong card (the back shown is another photo's front) and fix it in two steps:

1. Press **No back (Keine Rückseite)** on that card. The photo now stands alone, and the image that was wrongly its back shows up as a card named "Waiting back" (**Waiting backs (Wartende Rückseiten)**).
2. Press **Shift from here (Ab hier verschieben)** on that waiting back. It becomes the front of the next photo, and every image after it moves with it, so each front meets its own back again.

If the cards are right now, the warnings disappear and the page shows **Nothing to check. (Nichts zu prüfen.)**. If the last image is left over without a partner, it stays as a waiting back: attach it with **Attach back (Rückseite zuordnen)** or discard it.

When a whole load looks right although it has a warning, press **Looks right (Sieht richtig aus)** on the load. When nothing is left to check, the page says **Nothing to check. (Nichts zu prüfen.)** and the photos appear in **Photos (Fotos)**.

You can select several cards (the checkbox on a card, or <kbd>X</kbd>) and act on all of them. For a whole load there are buttons to select all of its cards and to discard all of them ("Select all in load 1", in German "Alle in Stapel 1 auswählen", and the same with "discard"/"verwerfen"). If you started the session with the wrong pairing mode, choose the right one under **Pairing mode (Zuordnung von Vorder- und Rückseiten)** at the top of the session's cards and press **Switch and re-pair (Wechseln und neu zuordnen)**. You can also work with the keyboard: <kbd>←</kbd> and <kbd>→</kbd> move between the cards, and the keys of the table in [Keyboard shortcuts](#keyboard-shortcuts) do the actions.

A discarded image stays in the trash for 30 days. If you restore it, it goes back into its load, and the load is paired again. Manual fixes made in that load are undone ([Trash](#trash)).

## Upload from a phone

You can also bring scans in through the browser, for example photos you took with your phone camera.

1. Open **Import (Import)** and the tab **Upload (Hochladen)**.
2. Press **Drop scans here or choose files (Scans hierher ziehen oder Dateien auswählen)**. On a phone you can pick from the gallery or the file manager, or take a picture.
3. Choose the album under **Album (Album)** (or **No album (Kein Album)**) and press **Upload (Hochladen)**.

All uploaded files form one load and are paired like scans in the import folder: by file name in natural order (`IMG_2` before `IMG_10`), not in the order you picked them, as front, back, front, back. Take or name the files so that the front comes first, for example `IMG_0001` front, `IMG_0002` back, `IMG_0003` front, `IMG_0004` back. If a pair is wrong, the import check shows a warning and **Swap (Tauschen)** or **Shift from here (Ab hier verschieben)** fixes it.

_Add a back with the phone._ On a pair that has no back, in the session screen or in the import check, press **Add back (Rückseite hinzufügen)**. Your phone offers the camera or a file. Take a picture of the back, straight from above and with good light; the back is attached to that photo.

## Photos and dates

Open **Photos (Fotos)** for the grid. It is sorted by date; photos without a date come last, in the order they were scanned (shown as **Undated (Ohne Datum)**). Use the filters (**Filters (Filter)**) to narrow it down: **Album (Album)**, **Tag (Schlagwort)**, **Undated only (Nur ohne Datum)**, **Open suggestions (Offene Vorschläge)**, **Export (Export)**, **Needs crop check (Zuschnitt prüfen)**, **Rescan? (Neu scannen?)** and **Automatic dates (Automatische Daten)**. **Reset filters (Filter zurücksetzen)** clears them.

Press a photo to open it. The photo page shows the front and, under it, the back. Press **Previous (Zurück)** or **Next (Weiter)** (or <kbd>←</kbd>, <kbd>→</kbd>) to go to the neighbours in the grid; <kbd>Esc</kbd> goes back to the grid. At the first and the last photo the matching button is greyed out. Editors and admins see three tabs next to the photo: **Details (Angaben)** with the fields, **Quality & export (Qualität & Export)** with the scan quality and what gets exported, and **History (Verlauf)**. The tab you chose stays in the address (`#quality`, `#history`), after a reload and on Previous and Next. Viewers only have the details. The number keys accept suggestions while Details is open; on the other tabs a digit does nothing.

### The fields

Under **Details (Angaben)**:

| Field | What to put in |
|---|---|
| **Taken (Aufgenommen)** | The date, see below. |
| **Own description (Eigene Beschreibung)** | What you know about the photo. |
| **Back text (Text der Rückseite)** | What is written on the back, in the original wording and spelling. |
| **Names on the back (Namen auf der Rückseite)** | People named on the back, one name per line. |
| **Caption (Bildunterschrift)** | What the photo shows. If the AI wrote it, it is marked as AI text. |
| **Place (Ort)** | **Place name (Ortsname)** and, if you know them, **Latitude (Breitengrad)** and **Longitude (Längengrad)**. While you type the name, matching places are listed (from 2 characters, after a short pause); choosing one fills the coordinates and keeps the name you typed, except when you typed only the start of the name: then the name of the place is taken. Paste a pair like `51.1079, 17.0385` into either coordinate field to fill both. **Pick on map (Auf der Karte wählen)** opens the [map picker](#places). A name without coordinates does not appear on the map in Immich; the form tells you so. |
| **Tags (Schlagwörter)** | Type to find or **Add a tag (Schlagwort hinzufügen)**. |
| **Albums (Alben)** | The albums of the photo. Type to search; recently used ones come first. |

Press **Save (Speichern)**. Until you do, the page says **Unsaved changes (Ungespeicherte Änderungen)**.

### Type a date

Type the date the way you would write it. Under the field Umseitig shows at once how it understood it, for example "Sommer 74 → Sommer 1974, ungefähr" ("Summer 74 → Summer 1974, approximate" in English). If that is not what you meant, change the text before you save. A date that makes no sense (31.2.74, a date in the future) is refused with a reason.

The day comes before the month. Two-digit years mean 19xx; if the album period lies in another century that fits, that century is used. A date without a time is stored as 12:00.

| You type | Umseitig understands | Approximate |
|---|---|:-:|
| `14.6.74`, `14.6.1974`, `14. Juni 1974`, `1974-06-14` | 14 June 1974 | |
| `14.6.74 15:30` | 14 June 1974, 15:30 | |
| `14.6.1974 mittags` (noon) | 14 June 1974, 12:00 | |
| `14.6.1974 abends` (evening) | 14 June 1974, 19:00 | |
| `Juni 74`, `6.74` | June 1974 | |
| `1974`, `74` | 1974 | |
| `Sommer 74`, `Frühjahr 1974`, `Herbst 1974`, `Winter 1974` | the season of that year | yes |
| `Weihnachten 74`, `Ostern 1974`, `Pfingsten 1974` | the holiday of that year | yes |
| `ca. 1960`, `um 1960` | 1960 | yes |
| `1974–76` | 1974 | yes |
| `1960er`, `60er Jahre` | the 1960s | yes |
| `13.5.` | no date yet (see below) | |

**Approximate** means the date is a good guess, not a fact. Seasons, holidays, `ca.` and ranges are always approximate. The photo keeps the text you typed next to the calculated date, and the exported description says that the date is approximate.

A day and month without a year (`13.5.`) cannot be saved as a date: the field says that the year is missing and that the text is kept. If the photo's album has a period and the day falls inside it in exactly one year, Umseitig offers the full date as a button, for example "13. Juli 1974 verwenden" ("Use 13 July 1974" in English) for `13.7.` in an album with the period "Sommer 1974". Press the button to take the date, then **Save (Speichern)**. A day outside the period gets no offer; the text stays and the photo remains undated.

A part of the day (`mittags`, `abends`, …) needs a full day. `Juni 1974 abends` is refused.

### Rotate and crop

- **Rotate left (Nach links drehen)** and **Rotate right (Nach rechts drehen)** turn the front or the back. The turn shows at once. Several turns within a second are saved together. With the keyboard: <kbd>R</kbd> turns clockwise, <kbd>Shift</kbd>+<kbd>R</kbd> counter-clockwise.
- **Crop (Zuschneiden)** shows four corners. Drag them, or choose a corner and move it with the arrow keys (<kbd>Shift</kbd> moves further). **Save crop (Zuschnitt speichern)** keeps it, **Reset (Zurücksetzen)** goes back to the automatic crop, **Cancel (Abbrechen)** drops your change. A round loupe shows the corner enlarged.
- If Umseitig was not sure about the crop, the photo has **OK as it is (Passt so)**. Press it when the crop is fine; the photo then leaves the **Needs crop check (Zuschnitt prüfen)** list.
- Front and back are turned and cropped separately. The original file is never changed.

### History, undo and conflicts

**History (Verlauf)** on the photo page lists every change with who made it. **Undo (Rückgängig)** takes one change back; **Undo whole batch (Ganze Änderung rückgängig)** takes back everything that was changed together, for example a bulk edit. An undo is refused if the value was changed afterwards.

If another person saved the same photo while you were editing, you see **Someone changed this photo (Jemand hat dieses Foto geändert)** with both values. Choose **Keep mine (Meine behalten)** or **Take theirs (Deren übernehmen)** for the fields in question.

### Edit several photos at once

Select photos in the grid (the checkbox on a tile, <kbd>X</kbd> on a focused tile, or the checkbox "Select all loaded photos (n)", in German "Alle geladenen Fotos auswählen (n)"). The bar **Selected photos (Ausgewählte Fotos)** offers **Set date (Datum setzen)**, **Set place (Ort setzen)**, **Tags (Schlagwörter)**, **Album (Album)**, **Rotate (Drehen)** and **Move to trash (In den Papierkorb)**. **Set place** offers the same matching places as the photo page. A bulk change applies to all selected photos at once, or to none. At most 1000 photos can be changed at once.

For a bulk date without a year (`Sommer`), the year comes from each photo's album.

## Albums and tags

**Albums (Alben)** shows every album with its cover, its period and its progress, for example "12 of 31 reviewed".

- **Create album (Album anlegen)** makes an empty album. Photos you import with a session get their album automatically.
- **Edit album (Album bearbeiten)** opens a form on the album page. It sets **Name (Name)**, **Description (Beschreibung)**, **Period (Zeitraum)**, **Place (Ort)** and **Notes (Notizen)**. Write what the envelope says: it helps the AI and you.
- The **Period (Zeitraum)** is the time the photos of the album were probably taken, for example `1987`, `Sommer 1987`, `1985–87` or `Juni 1990`. A date outside the period is not saved by the AI on its own, and the period can date all undated photos at once (**Date undated photos with the period (Undatierte Fotos mit dem Zeitraum datieren)** on the album page).
- The cover is the envelope scan; without one it is the first photo. To choose another one, select a photo in the album and press **Use as cover (Als Titelbild verwenden)**.
- **Remove from album (Aus Album entfernen)** takes selected photos out of this album; they stay in the library. **Delete album (Album löschen)** deletes the album, never its photos.
- A photo can be in several albums. Add or remove albums on the photo page (**Albums (Alben)**), or for a selection with the bulk bar.

**Tags (Schlagwörter)** are free labels. A tag is created when you add it to a photo. Everyone sees **Tags (Schlagwörter)** in the navigation; editors rename and delete there: **Rename (Umbenennen)** changes the name on all photos, **Delete tag (Schlagwort löschen)** removes it from all photos and keeps the photos.

## Places

**Places (Orte)** lists the places you named yourself: the name, other names for it (for example "Oma's" for "Grandma's house"), the coordinates and a link to OpenStreetMap. Everyone sees the list; on a phone it is under **More (Mehr)**. Editors create, edit and delete places there (**New place (Neuer Ort)**, **Edit place (Ort bearbeiten)**, **Delete place (Ort löschen)**). A place needs a name and both coordinates; **Other names (Andere Namen)** takes one name per line, up to 50.

- In every place field an editor can choose **Create place "…" (Ort "…" anlegen)** at the end of the matches. The dialog starts with the name you typed; after saving, the field has the name and the coordinates.
- Typing a name or one of its other names in a place field lists your places first. If you choose a place that only matched by similar words, a button offers **Remember "…" as a name for … (… als Namen für … merken)**. A place that the AI read under another name offers the same after you accept it, as a message at the top.
- **Pick on map (Auf der Karte wählen)** sits under the coordinates of every place field and in the dialog of a custom place. Search for a place, paste a pair like `48.2, 16.37` into the search box, click or tap the map, or drag the pin, to set the point. The pin is a button: <kbd>Tab</kbd> to it and move it with the arrow keys (<kbd>Shift</kbd> with an arrow moves it further). On a phone, move the map with two fingers; one finger scrolls the page. **Use this point (Diesen Punkt übernehmen)** fills the latitude and longitude of the field. The name changes only when you chose a search result, by the same rule as the place field. Without a map (your admin switched it off, or your browser lacks WebGL2) you still get the search and the two coordinate fields. Your browser loads the map from a tile server, which learns the area you look at; see [Map](operations.md#map).
- A place used by photos can be renamed or moved. Afterwards **Also update the photos that use it? (Auch die Fotos aktualisieren, die ihn verwenden?)** asks whether the photos that have the old coordinates (and, for a rename, the old name) get the new values. Yes changes them like any edit, so it appears in their history, and the message **Undo (Rückgängig)** undoes it for all of them at once. No leaves the photos as they are. Albums are never changed: the ones that use the old place are listed with links, so you can change them by hand.

## Review AI suggestions

If your admin has set up the AI, it reads the backs and fronts after the import and proposes values. A suggestion is never saved by itself, except for the dates described below. The review is the place to say yes or no.

What can be suggested: the date, the text of the back, names, the place, a caption, the rotation of a front or back, and, from the envelope, the album's period, place and notes.

To start, open **Review (Prüfen)** in the navigation, or open **Photos (Fotos)**, tick the filter **Open suggestions (Offene Vorschläge)** and press **Review suggestions (Vorschläge prüfen)**. The screen shows one photo at a time (the progress reads like "3 of 12 reviewed"): the front with the back under it on the left, the suggestions on the right, each with its number; **Accept all (Alle übernehmen)** and **Ignore all (Alle ignorieren)** under the list. Only the list scrolls when it is long. On a phone everything is one column, and both images can be zoomed.

For every suggestion you see the value, where it comes from (the line "From: …", in German "Quelle: …", for example a reader, the orientation check, the album period or the place database), and the text as it was read ("Read as: …", in German "Gelesen als: …"). Where both readers agree, it says so. Where the value differs from one you typed yourself, it warns that accepting replaces your value. A place that only adds coordinates to the name you saved says so ("Adds coordinates to …", in German "Ergänzt Koordinaten zu …") and keeps the name. The place database completes a saved place name this way once it knows the name. Each suggestion carries the number of its type (for example 3 for a place), the same on every photo and on the photo page; a number without a suggestion does nothing.

For each suggestion choose:

- **Accept (Übernehmen)**: the value is saved.
- **Edit (Bearbeiten)**: change the value, then **Save (Speichern)**.
- **Ignore (Ignorieren)**: the suggestion is dropped and does not come back unless a new reading gives a different value.

**Accept all (Alle übernehmen)** accepts all suggestions of the photo (or of the album), **Ignore all (Alle ignorieren)** ignores them all. Accept all never takes a place the AI matched to one of your own places, nor any place that comes with a **Which place? (Welcher Ort?)** question (whether the reader or the place database found it), and none that would replace a value you set: each of those needs its own accept. For a place, you may be asked **Which place? (Welcher Ort?)** when several places have that name; the choice shows the region and the number of inhabitants. Every choice keeps the name as it was read and only adds the coordinates of the chosen place; **Name only, without coordinates (Nur der Name, ohne Koordinaten)** adds none.

On a computer use the keys in [Keyboard shortcuts](#keyboard-shortcuts). On a phone, swipe to the next or previous photo and use the buttons to accept and ignore. A swipe alone never saves anything.

To give all undated photos of an album its period at once, use **Date undated photos with the period (Undatierte Fotos mit dem Zeitraum datieren)** on the album page (or in the review, when you started it for that album) and confirm with **Date photos (Fotos datieren)**. They get the period as an approximate date. Photos with a date or another suggestion are left alone, and you can undo it in the history of each photo.

_Automatic dates._ If your admin turned this on, a date is saved without review only when two different models read the same date from the same photo, the text follows the date rules without guessing, the date is not in the future and lies within the album period, and no person set or confirmed the date before. Such a photo carries the mark **auto (auto)**. **Automatic dates (Automatische Daten)** in the filters lists them. **Undo (Rückgängig)** on the photo takes one back, and **Undo dates saved without review (Ohne Prüfung gespeicherte Daten zurücknehmen)** on the album takes back all of that album.

Photos can be read again later (for example with a better model). Values you confirmed stay as they are; a different reading comes as a new suggestion.

## Duplicates and rescans

**Duplicates (Duplikate)** lists scans that look like the same photo: the same file imported twice, scans that look alike, or one turned. The number next to the entry shows how many pairs are open.

A pair appears some seconds to a minute after the import, when the scans have been compared. For each pair, Umseitig shows the two photos side by side, with their backs, and proposes the better scan (**Suggested: the better scan (Vorschlag: der bessere Scan)**).

- **Merge, keep left (Zusammenführen, links behalten)** and **Merge, keep right (Zusammenführen, rechts behalten)** keep the chosen photo. It takes over the back, date, tags and texts that it lacks; if both have a value you are asked which one stays. The other photo goes to the trash for 30 days; restoring it there undoes the merge. Copies that were already exported stay at their target.
- **Not a duplicate (Kein Duplikat)** removes the pair, and it is not suggested again. The message afterwards offers **Undo (Rückgängig)**.
- Keys: <kbd>←</kbd> and <kbd>→</kbd> choose the photo to keep, <kbd>Enter</kbd> merges, <kbd>N</kbd> means not a duplicate.

_Rescans._ Umseitig rates every scan by sharpness, resolution and exposure; the rating is shown on the photo page under **Scan quality (Scan-Qualität)** and is never exported. The filter **Rescan? (Neu scannen?)** in the grid lists weak scans. Scan these photos again and, if the new scan is better, merge the two in **Duplicates (Duplikate)**.

## Trash

Photos you delete and images you discard in the import check go to **Trash (Papierkorb)**. They stay there for 30 days (the page shows how many days are left), then they are deleted for good with their backs and files.

- Select entries and press **Restore (Wiederherstellen)** to get them back. A restored image goes back into its import load and the load is paired again; if the import is finished, it becomes a photo of its own.
- A photo that was merged away shows **Merged into another photo (In ein anderes Foto zusammengeführt)**. Restoring it undoes the merge. If the photo it was merged into was merged again later, restore both together.
- **Delete for good (Endgültig löschen)** removes entries now. Only admins can do this.

Move a photo to the trash with **Move to trash (In den Papierkorb)** on its page, or for a selection with the bulk bar. Both ask first.

## Export

Exporting turns photos into files that carry their information. Every exported file is a JPEG made from the untouched original with your rotation and crop applied. It contains:

- the date (as the date taken),
- a description: your own description, the back text, names that the back text does not contain, the caption, and a note when the date is approximate or only the year, month or season is known,
- the tags,
- the place (GPS position and place name).

What is not exported: the back (never) and the quality rating. The album decides the folder or the Immich album; in Immich, the album's description, period, place and notes become the album's description. Photos without a date have `undated` in their file name.

_Download a single photo._ On the photo page press **Download JPEG (JPEG herunterladen)** for the exported file, or **Download original (Original herunterladen)** for the scan as it came from the scanner.

_Download several photos as a ZIP._ Select photos and press **Download (Herunterladen)**. A ZIP holds up to 1000 photos, one folder per album.

_Send an album to a folder or to Immich._

1. Open the album (or select photos in **Photos (Fotos)**). In an album tick the checkbox "Select all loaded photos (n)", in German "Alle geladenen Fotos auswählen (n)".
2. In the bar **Selected photos (Ausgewählte Fotos)** press **Export… (Exportieren…)**.
3. Under **Target (Ziel)** choose the target your admin set up (the first one in the list is already chosen: check that it is the one you want). The dialog shows how many photos are sent, how many have no date, and how many were already sent to this target.
4. If you want to send the ones already sent again, tick **Send the ones already sent again (Schon gesendete Fotos noch einmal senden)**. For a folder this writes new files with a new number, never over old ones; for Immich a second copy may appear.
5. Press **Start export (Export starten)**. The export runs on the server, also if you leave the page. **Show progress (Fortschritt anzeigen)** opens the run.

A selection of up to 5000 photos can be sent in one export. If photos of a selection are in several albums, each goes to the album it was imported into.

Before you send, check how many photos are undated or not yet reviewed: the dialog and the filters **Undated only (Nur ohne Datum)** and **Open suggestions (Offene Vorschläge)** tell you.

_The Exports page._ **Exports (Exporte)** lists every export with its state (**Waiting (Wartet)**, **Running (Läuft)**, **Done (Fertig)**, **Failed (Fehlgeschlagen)**) and progress. **Details (Details)** shows each photo: **Sent (Gesendet)**, **Done (Fertig)**, **Already there (Schon vorhanden)**, **Skipped (Übersprungen)** or **Failed (Fehlgeschlagen)** with the reason. Press **Retry (Wiederholen)** on a failed photo or **Retry all (Alle wiederholen)**. A target that cannot be reached makes the run wait and try again.

Changes you make after the export are not sent again. Send the photo again with **Send the ones already sent again (Schon gesendete Fotos noch einmal senden)** only if you accept a second copy.

**What gets exported (Was exportiert wird)**, on the **Quality & export (Qualität & Export)** tab of the photo page, shows exactly what will be written: the tags, what is sent to Immich, and the file names.

## Send to Immich

An Immich target works like a folder target; your admin sets it up with the address of the Immich server and a key. The photos then belong to the Immich user who owns the key.

What arrives in Immich:

- the photo file with its date, description, tags and place inside it,
- an Immich album with the name of the Umseitig album (an album of that name is reused; photos without an album are not added to an album), with the album's description, period, place and notes as the Immich album's description,
- for photos without a date: the scan date as the file date and the tag `date unknown` (`Datum unbekannt` when the export language is German). Filter by that tag in Immich to date these photos later.

### Where each field ends up

| In Umseitig | In Immich |
|---|---|
| **Taken (Aufgenommen)** | The date of the photo; the time you entered stays as it is. With a position (latitude and longitude), Immich shows it in the time zone of that place without converting it; without a position, it takes the time as UTC. |
| An approximate date, or only a month, season, year or decade | The first day of it at 12:00 (Summer 1974 shows as 1 June 1974). The description says what is known, for example "Datum: Sommer 1974 (ungefähr)". The text you typed for the date (such as `Sommer 74`) is not exported, on purpose: only the date it stands for. |
| A part of the day (`abends`) | The time it stands for (19:00); the description names the part of the day. |
| No date | The scan date, and a tag: `date unknown` in an English export, `Datum unbekannt` in a German export. |
| **Own description (Eigene Beschreibung)**, **Back text (Text der Rückseite)**, **Caption (Bildunterschrift)** | The description, in this order with the default template (your admin can change it). |
| **Names on the back (Namen auf der Rückseite)** | The description, if the back text does not contain them already. They do not become people in Immich. |
| **Tags (Schlagwörter)** | Tags. A `/` in a tag name makes nested tags: `Ausflüge/Ostsee` shows as `Ostsee` under `Ausflüge`. |
| **Latitude (Breitengrad)** and **Longitude (Längengrad)** | The position on the map. If reverse geocoding is enabled in Immich, it names the place itself from it, for example "Wrocław". |
| **Place name (Ortsname)** | Not shown. It is written into the file, but Immich ignores it and only shows the place it finds for the coordinates. A place name without coordinates does not reach Immich. |
| **Albums (Alben)** | The Immich album of the same name. Each photo goes into one album per export, see [Export](#export). |
| The album's **Description (Beschreibung)**, **Period (Zeitraum)**, **Place (Ort)** and **Notes (Notizen)** | The description of the Immich album, one per line, for example "Zeitraum: Sommer 1974 (ungefähr)" and "Ort: Breslau". When you change them, the next export into that album updates it, and the new text replaces a description that was edited in Immich. The album's coordinates are not sent: an Immich album has no field for them. If all four are empty, or several Umseitig albums have that name, the Immich album's description stays as it is. |
| The back | Never sent. What is written on it arrives as the back text. |
| **Scan quality (Scan-Qualität)** | Never sent. |

Good to know:

- A photo that Immich already has (the same file) is not uploaded again.
- If a photo of that file was moved to Immich's trash, Immich still answers with it. Umseitig then reports it as failed with the message "This photo is in the trash of Immich. Restore it there or delete it for good, then retry." Restore it in Immich or delete it there for good, then press **Retry (Wiederholen)** on the Exports page.
- If Immich says that it is busy or answers with a server error, Umseitig tries again by itself.
- If the key is rejected or lacks permissions, the page names it. Tell your admin.
- If a photo was sent but could not be added to its album, it says so; retry that photo.
- Sending again: photos already sent to the same target are skipped. **Send the ones already sent again (Schon gesendete Fotos noch einmal senden)** warns that a second copy may appear.

## Keyboard shortcuts

Press <kbd>?</kbd> on the photo page, the review and the import check to see the list for that screen (**Keyboard shortcuts (Tastenkürzel)**). The keys work when no text field is in use.

Photo page:

| Key | Does |
|---|---|
| <kbd>J</kbd>, <kbd>→</kbd> | Next photo |
| <kbd>K</kbd>, <kbd>←</kbd> | Previous photo |
| <kbd>B</kbd> | Go to the other side (front or back) |
| <kbd>R</kbd>, <kbd>Shift</kbd>+<kbd>R</kbd> | Rotate clockwise, counter-clockwise |
| <kbd>C</kbd> | Crop |
| <kbd>1</kbd> – <kbd>9</kbd> | Accept the suggestion with that number. The number belongs to the type: 1 period, 2 date, 3 place, 4 back text, 5 names, 6 caption, 7 notes, 8 rotation of the front, 9 rotation of the back. |
| <kbd>1</kbd> | Also takes the date the **Taken (Aufgenommen)** field offers |
| <kbd>Esc</kbd> | Back to the grid (first closes an open crop) |
| <kbd>?</kbd> | Show or hide the list |

Review:

| Key | Does |
|---|---|
| <kbd>A</kbd> | Accept all suggestions of the photo |
| <kbd>I</kbd> | Ignore all suggestions of the photo |
| <kbd>1</kbd> – <kbd>9</kbd> | Accept the suggestion with that number. The number belongs to the type: 1 period, 2 date, 3 place, 4 back text, 5 names, 6 caption, 7 notes, 8 rotation of the front, 9 rotation of the back. |
| <kbd>Shift</kbd>+<kbd>1</kbd> – <kbd>9</kbd> | Ignore the suggestion with that number |
| <kbd>E</kbd> | Edit a suggestion (the one in focus, else the first) |
| <kbd>J</kbd>, <kbd>→</kbd> | Next photo |
| <kbd>K</kbd>, <kbd>←</kbd> | Previous photo |
| <kbd>Esc</kbd> | Back |
| <kbd>?</kbd> | Show or hide the list |

Import check (the focus is on a card):

| Key | Does |
|---|---|
| <kbd>←</kbd>, <kbd>→</kbd>, <kbd>J</kbd>, <kbd>K</kbd> | Previous or next photo |
| <kbd>X</kbd> | Select or unselect the photo |
| <kbd>S</kbd> | Swap |
| <kbd>N</kbd> | No back |
| <kbd>A</kbd> | Attach back |
| <kbd>H</kbd> | Shift from here |
| <kbd>D</kbd> | Discard |
| <kbd>C</kbd> | Looks right |
| <kbd>?</kbd> | Show or hide the list |

Photo grid and duplicates:

| Key | Does |
|---|---|
| <kbd>X</kbd> on a focused tile | Select or unselect the photo |
| <kbd>←</kbd>, <kbd>→</kbd> in Duplicates | Choose the photo to keep |
| <kbd>Enter</kbd> in Duplicates | Merge |
| <kbd>N</kbd> in Duplicates | Not a duplicate |

All screens work with the keyboard alone: <kbd>Tab</kbd> moves forward, <kbd>Shift</kbd>+<kbd>Tab</kbd> back, <kbd>Enter</kbd> and <kbd>Space</kbd> press, <kbd>Esc</kbd> closes a dialog.

## Terms

| Term | Meaning |
|---|---|
| Photo (Foto) | One paper photo. It always has a front and may have a back. |
| Back (Rückseite) | The scan of the reverse side. It is used for reading information and is never exported. |
| Album (Album) | Usually one envelope. |
| Session (Sitzung) | The time between **Start listening (Zuhören starten)** and **Stop (Stopp)** for one user. |
| Load (Stapel) | The sheets fed into the scanner in one go, about 10 carrier sheets. An envelope usually needs several loads. |
| Import check (Importprüfung) | The place where pairing problems are resolved. |
| Suggestion (Vorschlag) | A value proposed by the AI or taken from the album, not yet confirmed. |
| Target (Ziel) | A place photos are exported to, such as an Immich server or a folder. |
