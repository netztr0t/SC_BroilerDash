# Entwicklung

[← zurück zur Übersicht](../README.md)

## Aufbau

```
Star Citizen ──gRPC 127.0.0.1:2942──► bridge.py ──HTTP/SSE :8742──► Browser (web/index.html)
                                         │
                                         ├── Game.log (nur lesen)        → Auftragsliste
                                         ├── Star Citizen Wiki API       → Missionen, Orte, Rohstoffe, Fahrzeuge
                                         └── Windows-Texterkennung       → Auto-Lesen (nur wenn eingeschaltet)
```

Browser können kein gRPC. `bridge.py` liest den Telemetrie-Stream, wandelt ihn in JSON um und schickt ihn per
Server-Sent Events an die Seite. Die Oberfläche ist eine einzige Datei (`web/index.html`) ohne Build-Schritt
und ohne Fremdbibliotheken.

| Datei / Ordner | Inhalt |
|---|---|
| `bridge.py` | gRPC-Client, HTTP-Server, Wiki-Abfragen, Game.log-Leser, Texterkennung |
| `web/index.html` | die ganze Oberfläche (HTML, CSS, JS) |
| `web/sw.js`, `web/manifest.webmanifest`, `web/icon-*.png` | App-Installation auf dem Tablet (Icons: `tools/make_icon.py --web`) |
| `lan_tls.py` | eigene CA und Server-Zertifikat für https im Heimnetz |
| `updater.py` | Update-Knopf (`git fetch` + `merge --ff-only`) und Neustart: `bridge.py` läuft als Kindprozess, Exit-Code 42 startet ihn neu |
| `web/signatures.json` | mitgelieferte Erz-Signaturen (Auszug aus der Wiki API) |
| `mock_server.py` | Test-Server mit erfundenen Daten, Passphrase `mock` |
| `proto/` | Proto-Dateien aus dem Star Citizen SDK (unverändert) |
| `generated/` | aus `proto/` erzeugter Python-Code (nicht eingecheckt) |
| `start.bat` | richtet `.venv` und `generated/` ein und startet die Bridge |
| `build.ps1`, `installer/`, `tools/` | Installer bauen (PyInstaller + Inno Setup), Programm-Icon |
| `AKTIONEN.md` | alle Aktionen, die das Spiel über `ListTriggerableActions` meldet |
| `docs/` | diese Doku und die Screenshots |

## Optionen

```bat
.venv\Scripts\python bridge.py [Optionen]
```

| Option | Zweck |
|---|---|
| `--mock` | mit `mock_server.py` statt dem Spiel verbinden |
| `--passphrase …` | Passphrase (sonst `passphrase.txt`, Umgebungsvariable `SC_TELEMETRY_PASSPHRASE` oder Abfrage im Browser) |
| `--target host:port` | andere gRPC-Adresse (Standard `127.0.0.1:2942`) |
| `--port 9000` | anderer HTTP-Port (Standard 8742) |
| `--host 0.0.0.0` | Dashboard im ganzen LAN freigeben, **ohne Schlüssel** (alt; besser der Tablet-Zugang im Dashboard) |
| `--remote-actions` | mit `--host 0.0.0.0`: Schalter auch von anderen Geräten erlauben |
| `--no-focus` | Spielfenster vor Aktionen nicht nach vorn holen |
| `--game-log PFAD` | Pfad zur `Game.log` (Standard: wird auf allen Laufwerken gesucht, LIVE/PTU/EPTU/…) |
| `--no-game-log` | `Game.log` nicht lesen (keine Auftragsliste) |
| `--open` / `--no-open` | Browser beim Start öffnen oder nicht |

Tablet als Bedienteil: im Dashboard *Tablet* einschalten (siehe README). Die Bridge startet dann einen zweiten
Webserver auf der LAN-Adresse des PCs (gleicher Port). Dort braucht jede Anfrage den Schlüssel: einmal als `?k=…` aus dem
QR-Code, danach als Cookie `sct` (HttpOnly, SameSite=Lax). `/tablet` und `/passphrase` gehen nur vom PC selbst.
Einstellung und Schlüssel liegen in `tablet.json` (Konfigurationsordner, nicht im Repo).

Derselbe Port spricht http und https; `QuietServer.finish_request` erkennt TLS am ersten Byte. `lan_tls.py` erzeugt die CA
(auf private Netze beschränkt) und das Server-Zertifikat in `%LOCALAPPDATA%\SC-Telemetrie\tls`. Fehlt `cryptography`, bleibt
es bei http. Ohne Schlüssel erreichbar sind nur `/ca.crt`, das Manifest, `/sw.js` und die Icons. POST-Anfragen mit fremder
`Origin` werden abgelehnt.

## Test ohne Spiel

```bat
.venv\Scripts\python mock_server.py            :: Port 2943, Passphrase "mock"
.venv\Scripts\python bridge.py --mock
```

Der Mock spielt eine Schleife ab. Mit `--offset` springst du direkt an eine Stelle:

| Offset (s) | Abschnitt |
|---|---|
| 0 | Start, Flug |
| 30 | Quantum-Sprung |
| 70 | Gefecht (Sitz im Waffenmodus) |
| 95 | Scannen |
| 105 | Abbau |
| 120 | zu Fuß |
| 136 | Bodenfahrzeug |

Zwei Aufträge wechseln sich ab, damit Auftragswechsel und Revisionen getestet werden.

## Layout

Die Seite hat drei feste Spalten (`<div class="col">` in `main`): `local` (Vor Ort), `ship` (Schiff), `situ`
(Situation). Rechts daneben liegt die Schalterleiste `<aside id="rail">` (sticky); `main` und Leiste stecken in
`.stage`. Die Kopfzeile trägt links Pilot und Vitalwerte (`#vit`), rechts den
Standort mit Umgebung, Jurisdiktion, aUEC und CrimeStat (`#hdr-loc`); eine Standort-Kachel gibt es nicht mehr.

- **Seiten** (`PAGES`): `foot`, `combat`, `mining`, `salvage`, `cargo`. `updatePage()` (aus `render()`) wählt die
  Seite: zu Fuß `foot`; im Fahrzeug die Situation, sonst die letzte Situation dieses Schiffs, sonst die Rolle aus dem
  Wiki (`roleDef`). Ein Klick auf einen Reiter setzt `pagePin`; er gilt bis zum nächsten Wechsel von `mode`.
- `data-show` an einer Kachel nennt die Ansichten (`foot`, `flight`, `vehicle`, `idle`), in denen sie erscheint.
  Ein `?` dahinter heißt: nur, wenn es passt (zu Fuß: Abbau nur bei Handabbau, Waffen nur mit Waffen). `applyView()`
  rechnet mit `viewMode`: eine Flug-Seite zeigt die Schiffskacheln auch zu Fuß, die Fuß-Seite die Fußkacheln auch im
  Schiff, damit man jede Seite jederzeit einrichten kann.
- Pro Seite steht in `localStorage["sc-page:<seite>"]` `{cols, off}`: die Reihenfolge je Spalte und die
  ausgeblendeten Kacheln (Klasse `page-off`). Ohne Eintrag gilt `PAGE_OFF` und als Reihenfolge die alte gemeinsame
  Anordnung `sc-layout-cols` bzw. der Standard; die Kachel der Seite (`PAGE_CARD`) steht oben. localStorage gilt je
  Origin und Browser, also hat jedes Gerät seine eigenen Seiten.
- Die Situation kommt aus dem Sitzmodus (`operator_mode`): Scannen/Mining → Abbau, Salvage → Bergung,
  Combat/Turret/Missile → Waffen. Die passende Kachel bekommt `situ-on` (nur Hervorhebung).
- Eine Spalte ohne sichtbare Kachel klappt per CSS (`:has`) weg.
- Drag & drop verschiebt die DOM-Knoten zwischen den Spalten und speichert in die aktuelle Seite.
- Schalter mit `rail: true` in `CONTROLS` landen in der Leiste (Klasse `pw rb`), in fester Reihenfolge.
- **Ansicht** (`localStorage["sc-ui"]` = `auto`, `pc`, `tablet`, auch `?ui=…`): Das Skript im `<head>` setzt vor dem ersten
  Zeichnen `html.lite` (Touch-Gerät: keine Schatten, Filter, Masken; Ziele ab 48 px; 10 Frames/s) und `html.tab` (dazu
  Querformat ab 960 px: Seite ohne Scrollen). Im Tablet-Layout hat jede Seite mehrere Bildschirme.
- **Bildschirme** (`VIEWS`): je Seite Kennung, Symbol, Name, Kacheln links/rechts und die Tasten darunter; gespeichert unter
  `sc-tab-view:<seite>.<bildschirm>`. `autoView()` wählt, `viewPin` hält einen fest. `minePhase()` unterscheidet Suchen
  und Brechen (`operator_mode`, `rockAt`, `radarAt`). Schalter, die der Bildschirm nicht braucht, liegen in `#stash`;
  jeder Schalter muss in mindestens einem Bildschirm vorkommen.
- Alle Hardkeys sind Quadrate der Seite `--key` (höchstens sieben je Spalte, *Restlicht* liegt deshalb unten; *Flug* und *Quantum* teilen sich links einen Platz); kurze Namen dafür stehen in `SHORT`.
- Gezielte Erzsuche: `orePick` (Namen, `localStorage["sc-ore-pick"]`, je Gerät), Stufen in `ORE_TIERS` (aus `tier` der
  Signaturtabelle). `pickFit()` verlangt genau n × Signatur (n ≤ `PICK_KMAX`), `jobFit()` des Auftrags hat Vorrang. Die
  Bridge bekommt die Signaturen in `job` mit und liest die ersten acht bevorzugt.
- Notizbuch: Inhalte stehen in `NOTES` (Kategorie → Einträge mit Bild, wann, Wirkung). Eine neue Kategorie ist ein Eintrag dort
  und fürs Tablet ein Bildschirm in `VIEWS.notes`. Bilder lädt der Browser aus dem Wiki; offline bleibt ein gezeichnetes Symbol.
- Die Metallmaserung der Tasten (`--brush`) ist eine kleine Kachel aus `tools/make_metal.py`; Reflexe, Nieten und Kanten sind CSS-Verläufe.
- Der Schmutz auf dem Bildschirm ist ein festes Bild (`--dirt`, Daten-URI in `index.html`) aus `tools/make_dirt.py`. Nach
  einer Änderung dort das Skript neu laufen lassen.
- Tasten werten Berührungen selbst aus (`downs`), nicht über den Klick des Browsers: Der ging verloren, wenn der Finger
  rutschte. Bildschirmtasten wirken beim Aufsetzen, Schalter beim Loslassen; ab 900 ms (`LONG`) erscheint nur der Name.
- `fitScreen()` setzt die Größe (CSS `zoom`, 1,65 bis 1,15): so groß, dass keine Spalte scrollt. `shieldLeds()` steuert die LEDs.
- Grenze für Web-Funktionen ist Chrome 138 (letzte Version für Android 8.1). Animiert wird dort nur `transform`/`opacity`.
- **Schalterzustand:** `ctlState()` liefert Klasse und Text. `state` gibt `true`/`false` nur bei einem gemeldeten Zustand
  zurück, sonst `undefined` (→ „unbekannt“, bei `optional: true` „n. v.“). `move` meldet eine laufende Bewegung.
  Einmal-Aktionen (`once`) haben keine Lampe, außer sie haben `live` oder `opmode`.
- Emotes: Liste `EMOTES` in `index.html` (Aktion ohne `emote_`, Name, optional Symbol; mit Symbol auch als Taste `e-…`)
  und in `bridge.py`. Sie sind nur zu Fuß frei.
- Neue Schalter: Eintrag in `CONTROLS` (`index.html`) und die Aktion in `ALLOWED_ACTIONS` (`bridge.py`). Ein Knopf
  erscheint nur, wenn das Spiel die Aktion anbietet.

## HTTP-Schnittstelle der Bridge

| Pfad | Inhalt |
|---|---|
| `GET /events[?hz=10]` | SSE-Stream mit den Telemetrie-Frames als JSON. `hz` drosselt; Spielereignisse ausgelassener Frames kommen als `event: game`. Ohne neue Daten alle 5 s `event: ping` – kommt 12 s nichts, verbindet die Seite neu |
| `GET /ca.crt` | Zertifikat der eigenen CA (nur Tablet-Zugang) |
| `GET /mission?…` | Missionsbeschreibung aus der Wiki API |
| `GET /resources?…` | Rohstoffe eines Orts |
| `GET /contracts` | Aufträge der laufenden Sitzung aus der `Game.log`; dazu die in den letzten 24 h beendeten aus `logbackups/` (offene von dort nicht) |
| `GET /refinery`, `POST /refinery` | Raffinerieaufträge (`CONFIG_DIR/refinery.json`): `{orders:[{id, loc, what, minutes, submitted, done_at}], reported:[{at, loc, count}], places}`. POST `{op:"add", loc, what, minutes}` oder `{op:"remove", id}`. Fertigmeldungen („Refinery Work Order(s) … Completed at <Ort>“) aus der `Game.log` gehen an die offenen Aufträge dieses Orts, früheste Fälligkeit zuerst; verbrauchte Meldungen merkt sich `used` |
| `GET /gear` | Ausrüstung aus den `<AttachmentReceived>`-Zeilen der `Game.log`: `{found, at, items:[{port, class, id, kind, children}]}`. `Body_ItemPort` startet einen neuen Satz; dasselbe `id` an einem neuen Port ist ein Umstecken (Holster → Hand); Magazin/Modul/Optik hängen am zuletzt gemeldeten Gegenstand |
| `GET /maker-logo?maker=&class=` | SVG-Logo des Herstellers aus dem deutschen Wiki (`Kategorie:Logo_(Unternehmen)`), Name aus der Telemetrie oder dem Klassen-Kürzel (`GRIN_…`); nur die URL, der Browser lädt das Bild (CDN erlaubt CORS, es wird per CSS-`mask` in Akzentfarbe gezeichnet) |
| `GET /vehicle-image`, `/faction-image` | Bild-URL im Wiki (das Bild lädt der Browser selbst) |
| `GET /mining-gear` | Mining-Laser, Module und Gadgets aus dem Star Citizen Wiki (12 h zwischengespeichert): `{ok, lasers:[{cls, name, size, min, max, slots, mods}], modules:[{cls, name, active, power, uses, secs, mods}], gadgets:[{cls, name, mods}]}`. `power` ist der Leistungsfaktor, `mods` die Modifikatoren in % (`resistance`, `laser_instability` …). Der Bruch-Rechner der Seite rechnet damit: benötigt = 0,2 × Masse ÷ (1 − Widerstand × Faktor) |
| `GET /vehicle-power`, `/components`, `/item-name` | Energiebudget (mit `mining:[{port, laser, modules}]`, den Laserköpfen der Werksausstattung), Bauteile, Anzeigename und Bild (`/item-name` → `{found, name, image}`; Bild vom Gegenstand, sonst vom Grundmodell; nur Bild-Hosts, auf die die Wiki-API verweist) |
| `GET /actions` | vom Spiel gemeldete Aktionen |
| `POST /action` | Aktion auslösen (nur Aktionen aus `ALLOWED_ACTIONS`) |
| `GET/POST /tablet` | Tablet-Zugang: Status mit Link und QR-Code (SVG) bzw. `{on, new_key}`; nur vom PC |
| `POST /update` | neuesten Stand von GitHub holen, nur vom PC: `{state, …}` mit `current`, `updated`, `blocked`, `diverged`, `noupstream`, `nogit`, `release` (installierte Version), `busy`, `error` |
| `GET /signatures` | Signaturtabelle aller Erze (`schema` 2: jedes Erz mit `where` = [Ort, System, Planet, Typ, Anteil %, Gruppenanteil %], nach Anteil sortiert) |
| `GET/POST /scan-ocr` | Status bzw. Ein/Aus des Auto-Lesens (`{on, seat, job}`, POST nur von localhost; `job` = Signaturen der Auftragserze, die zuerst gelesen werden). Der Status enthält `last` und `recent` (die letzten 12 Werte) |

## Auto-Lesen (Texterkennung)

Die Klasse `ScanReader` in `bridge.py` liest mit der Windows-Texterkennung (`Windows.Media.Ocr`, Python-Pakete
`winrt-*`) und Pillow (`ImageGrab`).
- Sie arbeitet nur, solange die Seite alle paar Sekunden `on` sendet.
- Gelesen wird nur, wenn das Spielfenster vorne ist und `seat` wahr ist.
- Bilder bleiben im Speicher und werden nach dem Lesen verworfen.

**RS-Zahl:**
1. Lesebereiche in dieser Reihenfolge: um die letzte Fundstelle, die Bildmitte samt Cockpit-Bildschirmen
   (x 0,30–0,70, y 0,10–0,75, alle 0,6 s), das ganze Fenster (alle 3 s).
2. Erst nur weiße Schrift (Minimum aus R, G und B gegen einen Schwellwert). Findet das in der Mitte und um die
   Fundstelle nichts, folgen Graustufen und weiße Schrift weich, beide etwa 3-fach vergrößert (`deep`). So kommen die
   kleinen Zahlen mit farbigen Rändern unter dem Radar-MFD (z. B. Drake Golem) heraus.
3. Die Zahl muss das k-fache (1 bis 60) einer Erz-Signatur sein, auf 0,2 % genau.
4. Jeder Kandidat wird in einem engen Ausschnitt um ihn in 12 Varianten (weiß und grau, mehrere Größen) nochmal
   gelesen (`_vote`); es zählt nur eine klare Mehrheit. Das fängt z. B. „3,600“ statt „8,600“ ab.
5. Sie gilt, wenn sie zweimal gleich gelesen wurde.
6. Test ohne Spiel: `_find(bild, ox, oy, W, H, skip, deep)` nimmt ein fertiges Bild, z. B. einen Screenshot.

**Feld SCAN RESULTS:**

Einen Stein kennzeichnet nur seine Masse. Der Widerstand ändert sich, sobald Laser oder Module wirken (43 % → 54 % → 67 %).
`0.00 / 0 %` heißt: nichts im Visier (`NO_ROCK`).

1. Gesucht wird rechts der Mitte, jedes vierte Mal im ganzen Fenster. Danach folgt der Leser der Fundstelle.
2. Helle Schrift jeder Farbe bleibt erhalten (Maximum aus R, G und B). Findet das die Beschriftungen nicht, folgen
   Graustufen hart und weich (einfarbige HUDs auf hellem Grund, z. B. das bernsteinfarbene der Drake Golem).
3. Erkannt wird das Feld an den drei Beschriftungen *MASS / RESISTANCE / INSTABILITY* oder deutsch
   *MASSE / WIDERSTAND / INSTABILITÄT*. Sie müssen untereinander stehen, links bündig und gleichmäßig verteilt sein.
   Der Hintergrund (helles Gestein) wird vorher herausgerechnet: `_strokes` lässt nur stehen, was so dünn wie ein
   Buchstabenstrich ist.
4. Jede Zahl lesen zwei Leser, die abstimmen (`_number`): `hud_digits.py` vergleicht mit Mustern der HUD-Schrift (Windows
   verwechselt deren durchgestrichene Null), `_read` gibt Windows die Zahl dreimal hinter ihrer Beschriftung. Für
   kleine Schrift (Fensterhöhe um 1080 und darunter) gibt es eigene Muster (`g-`, `L-`). Schlägt das fehl, gilt der ältere Weg: Findet die erste Erkennung ihn nicht, wird die Zeile einzeln,
   vergrößert und auf mehrere Arten nochmal gelesen. Strenge Prüfungen (`_p_mass`, `_p_res`, `_p_inst`) verwerfen
   halbe Treffer.
5. Wertespalte: Der Wert muss rechtsbündig unter der Masse stehen. Sonst (oder wenn davor ein Block steht) zerlegt
   `_column` die Zeile anhand heller Pixelspalten in Blöcke (`_cells`), liest jeden allein (`_cell`: mehrere Arten,
   bis zwei übereinstimmen) und nimmt den Block in der Wertespalte. Der Block davor ist der Laser-Modifikator
   (`res_mod`, `inst_mod`, `_p_mod`; ein „+“ kommt oft als 4, 0 oder * heraus). Schmale Blöcke (der Zeiger ◂) fallen weg.
6. `side`: 1 = der Laser erhöht den Widerstand, −1 = er senkt ihn; aus dem Modifikator, sonst aus der Farbe (Rot gegen Grün).
   Der Bruch-Rechner rechnet den Laser dann nicht noch einmal ein.
7. Unter den drei Zeilen (`_below`, langsamer, nur bei neuem Stein und alle 6 s): Zeilen per Helligkeitsprofil
   (`_bands`), je Zeile Blöcke. Gelesen werden der Schwierigkeitsbalken (`diff` 0 = EASY … 4 = IMPOSSIBLE), *COMPOSITION
   1.31 SCU* (`scu`), Zeilen „41.58% CORUNDUM (RAW) 665“ (`comp_q` mit Qualität `q`) und *CARGO 23.84 / 32.00 SCU* mit
   den Zeilen „15.26 SCU CORUNDUM (RAW) 665“ (`hold` im Status: `{used, cap, items:[{scu, name, q}], at}`).
   `_fix` repariert Ziffern (B→8, S→5, Ø→0, „0/0“→%), `_mineral` gleicht Erznamen mit `MINERALS` ab, `_plausible`
   verwirft Lesungen, die weder Zahl noch Erz noch Überschrift sind.
8. Ein Stein gilt, wenn Masse und Widerstand zweimal gleich gelesen wurden. Danach erscheint er in `rock` von `/scan-ocr`.
9. `rock_why` sagt, woran es zuletzt lag, z. B. „Feld gesehen, Widerstand nicht gelesen“.

Zum Ausprobieren kann `_rock()` direkt mit einem Bild gefüttert werden: `_grab` ersetzen, sodass es einen Ausschnitt
des Testbilds liefert.

## Signatur-Tabelle neu erzeugen

Die Bridge sammelt die Tabelle aus allen Orten mit Rohstoffen in der Wiki API (gut 230 Abrufe, ca. 30 s). Sie
speichert sie als `signatures.json` im Programmordner, bei der Installation unter `%APPDATA%\SC-Telemetrie`, und
erneuert sie nach 7 Tagen im Hintergrund. Den mitgelieferten Stand aktualisieren:

```bat
.venv\Scripts\python -c "import json,bridge; open('web/signatures.json','w',encoding='utf-8').write(json.dumps(bridge.SignatureTable.build(),ensure_ascii=False))"
```

## Installer bauen

Voraussetzungen: Python 3.11+ und [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`).

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1 -Version 1.0.1
```

Ergebnis: `build-out/installer/SC-Telemetrie-Setup-<version>.exe`, rund 19 MB.
- Die Datei enthält Python, gRPC, die Texterkennungs-Pakete und `web/`.
- Installiert wird nur für den aktuellen Benutzer, ohne Adminrechte.
- `passphrase.txt` ist nicht enthalten.

## Nach einem Patch

Die API ist laut CIG zwischen Patches nicht abwärtskompatibel. Fehlen nach einem Patch Werte:
1. Die Proto-Dateien aus [cig-oss/starcitizen-sdk](https://github.com/cig-oss/starcitizen-sdk)
   (`crates/sc-telemetry-proto/proto`) nach `proto/` kopieren.
2. Den Ordner `generated/` löschen.
3. `start.bat` ausführen; es erzeugt `generated/` neu.

## Regeln für Beiträge

- **Nie einchecken:** `passphrase.txt`, Spielernamen, Logdateien, Screenshots aus dem echten Spiel mit
  persönlichen Daten. Die `.gitignore` deckt die üblichen Fälle ab.
- **Keine Spielgrafiken, Logos oder Modelle von CIG** im Repository. Bilder werden nur zur Laufzeit aus dem Wiki
  geladen. Screenshots für die Doku entstehen mit `mock_server.py` und zeigen die so geladenen Bilder.
- **An externe Dienste** nur Namen und IDs aus dem Spiel schicken, nie Spielerdaten.
- **Aktionen:** nur auf ausdrücklichen Klick des Spielers, keine Automatisierung (CIG Developer Terms).
