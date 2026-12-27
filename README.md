# SC BroilerDash – Live-Dashboard für Star Citizen

Ein Dashboard für den zweiten Monitor, das Tablet oder das Handy. Es zeigt live, was in Star Citizen gerade passiert:
Schiff, Schilde, Vitalwerte, Standort, Auftrag, Quantum-Antrieb, Energie und Abbau. Über die offizielle
**Game Telemetry API** von Star Citizen (ab Alpha 5.0) lassen sich auch einige Schiffsfunktionen schalten.

> **Inoffiziell.** Dieses Projekt ist unabhängig und wird weder von Roberts Space Industries noch von
> Cloud Imperium Games unterstützt oder empfohlen. Star Citizen ist eine Marke von Cloud Imperium Games.

![Dashboard im Flug](docs/bilder/dashboard-flug.webp)

*Die Telemetrie in den Bildern sind Testdaten aus `mock_server.py`. Schiffs-, Ausrüstungs- und Logobilder lädt das
Dashboard zur Laufzeit aus dem Star Citizen Wiki und von starcitizen.tools; sie gehören ihren Urhebern.*

> **Tablet:** Das Tablet-Layout ist für **10-Zoll-Tablets im Querformat** optimiert (1280 × 800, z. B. Samsung Galaxy
> Tab A 10.1). Mehr dazu unter [Tablet oder Handy](#tablet-oder-handy).

![Tablet-Layout beim Abbau](docs/bilder/tablet-abbau.webp)

---

## Inhalt

- [Was es kann](#was-es-kann)
- [Installation](#installation)
- [Im Spiel einschalten](#im-spiel-einschalten)
- [Bedienung](#bedienung)
  - [Aufbau und Ansichten](#aufbau-und-ansichten)
  - [Auftrag](#auftrag)
  - [Energie & Steuerung](#energie--steuerung)
  - [Raketenwarnung](#raketenwarnung)
  - [Abbau: Signatur-Rechner, Scan-Ergebnis, Bruch-Rechner](#abbau-signatur-rechner-scan-ergebnis-bruch-rechner)
  - [Seiten anpassen, Sprache, Einheiten](#seiten-anpassen-sprache-einheiten)
  - [Tablet oder Handy](#tablet-oder-handy)
- [Datenschutz](#datenschutz)
- [Häufige Probleme](#häufige-probleme)
- [Datenquellen und Lizenzen](#datenquellen-und-lizenzen)
- [Für Entwickler](docs/ENTWICKLUNG.md)

---

## Was es kann

| Kachel | Inhalt |
|---|---|
| **Flug / Fahrzeug** | Bild des Schiffs, daneben Tempo (km/h oder m/s), Höhe, Radarhöhe, Steigrate, Kurs, G-Last, Modus, Fahrwerk; darunter die Schilde als Draufsicht mit leuchtenden Bögen je Seite (1, 2 oder 4 – je nach Schiff; drei Ladeschichten, Farbe nach Ladung, Aufblitzen bei Treffern), Rumpf, Wasserstoff und Boost |
| **Vitalwerte** (Kopfzeile) | Gesundheit, Sauerstoff, Hunger, Durst, Körpertemperatur, Puls als Symbol und Wert; unter 50 % gelb, unter 25 % rot |
| **Auftrag** | verfolgter Auftrag mit Ziel, Zeitlimit und Beschreibung aus dem Wiki (eingeklappt, Klick klappt sie auf); alle angenommenen Aufträge der Sitzung zum Durchblättern |
| **Schalterleiste** (rechts) | ATC, Energie, Triebwerke, Fahrwerk, VTOL, Licht, Türen – immer am selben Platz |
| **Energie & Steuerung** | Schilde, Waffen, Flugbereit, Quantum, Ping, Schloss; Energiebudget des Kraftwerks |
| **Quantum-Antrieb** | Quantum-Treibstoff; Route als Grafik: Absprungort, Ziel, Schiffsposition, Ankunft, Restdistanz, Tempo; Spool und Kalibrierung |
| **Systeme** | Warnleuchten, Energie- und Flugassistenz-Status |
| **Waffen** | Feuerbereitschaft, Täuschkörper, Störsender, Waffenliste; Schalter für Waffenmodus, Gimbal, Staffelfeuer, Lead/Lag, Funkruf an das Ziel |
| **Raketenwarnung** | Meldet das Schiff eine anfliegende Rakete: großes rotes Banner über allem, roter pulsierender Rand und Alarmton, bis die Warnung endet |
| **Bergung** | Schalter für Bergungsmodus, Kopf-Auswahl, Fraktur/Zerlegen, Modifikator, Strahlabstand, Gimbal, Traktorstrahl |
| **Fracht** | Ladebereich bei ATC anfragen, Andocken, Türen, flüchtige Fracht abwerfen |
| **Abbau** | Mining-Schalter (die Modul-Tasten zeigen die Module, die im Bruch-Rechner je Schiff eingestellt sind), Signatur-Rechner, automatisches Lesen von RS-Zahl und Scan-Ergebnis (Masse, Widerstand, Instabilität), Bruch-Rechner: reicht dein Laser für diesen Stein? |
| **Rohstoffe** | welche Erze es am aktuellen Ort gibt, mit Häufigkeit und Signatur |
| **Ausrüstung** | was du trägst, aus der `Game.log`: Waffen (Holster, Hand, Rücken) mit Magazin, Werkzeug und Gadgets, Granaten, MedPens, Ersatzmagazine, Rüstung – mit Namen und (außer bei der Rüstung) Bildern aus dem Wiki |
| **Emotes** | nur zu Fuß: alle 34 Emotes des Spiels als Knöpfe, von Winken und Salut bis Tanzen |
| **Raffinerie** | deine Raffinerieaufträge: was wo abgegeben ist, Countdown bis fertig, Fertigmeldung des Spiels hakt ab |
| **Notizbuch** | Nachschlagen beim Spielen; bisher Kategorie *Med*: alle Medpens mit Bild, wann man sie nimmt und was sie bewirken |
| **Standort** (Kopfzeile, rechts) | Ort mit Pfad, Waffenstillstand, Bewegung, Umgebung (Außentemperatur, Strahlung, Atemluft, Schwerkraft, Druck; Warnungen färben den Wert), Jurisdiktion mit Abzeichen, aUEC, CrimeStat |
| **Ereignisse, Verlauf** | Ereignisprotokoll, Tempo der letzten 60 s |

<table>
<tr>
<td width="62%"><img src="docs/bilder/dashboard-kampf.webp" alt="Gefecht mit Warnungen"><br><em>Im Gefecht: Raketenwarnung, Schilde nach Seiten, Warnungen bei Treibstoff und Temperatur</em></td>
<td width="38%"><img src="docs/bilder/abbau-scan.webp" alt="Abbau mit Scan-Ergebnis"><br><em>Abbau: Scan-Ergebnis und Signatur-Rechner</em></td>
</tr>
</table>

---

## Installation

### Für Spieler: Installer

1. `SC-Telemetrie-Setup-<version>.exe` ausführen. Die Installation braucht keine Adminrechte, und Python ist schon enthalten.
   Den Installer gibt es unter **Releases** oder du baust ihn selbst (siehe [Entwicklung](docs/ENTWICKLUNG.md#installer-bauen)).
2. **SC Telemetrie** aus dem Startmenü starten. Ein kleines Konsolenfenster öffnet sich (offen lassen), dazu der Browser
   mit dem Dashboard.
3. Beim ersten Start fragt das Dashboard nach der **Passphrase** aus dem Spiel (siehe unten). Sie wird nur auf deinem PC
   gespeichert (`%APPDATA%\SC-Telemetrie`).

> **Windows-Warnung „Der Computer wurde durch Windows geschützt“:** Der Installer ist nicht digital signiert, darum
> warnt Microsoft Defender SmartScreen bei unbekannten Programmen. Auf **„Weitere Informationen“** klicken, dann auf
> **„Trotzdem ausführen“**. Ob die Datei echt ist, zeigt ihre Prüfsumme: in PowerShell
> `Get-FileHash "$env:USERPROFILE\Downloads\SC-Telemetrie-Setup-<version>.exe"` und mit dem SHA-256-Wert in den
> Release-Notizen vergleichen.

### Aus dem Quellcode

Voraussetzung: Windows und Python 3.11 oder neuer.

```bat
git clone https://github.com/netztr0t/SC_BroilerDash.git
cd SC_BroilerDash
start.bat
```

`start.bat` richtet beim ersten Mal die Python-Umgebung ein, erzeugt den gRPC-Code und öffnet http://localhost:8742/.
Die Passphrase kann auch in eine Datei `passphrase.txt` (eine Zeile) neben `bridge.py` – diese Datei wird nie
eingecheckt.

**Aktualisieren:** In der PC-Ansicht oben rechts auf **Update** klicken. Das Dashboard holt den neuesten Stand von GitHub
und startet sich bei Bedarf selbst neu. Selbst geänderte Dateien überschreibt es nie, es meldet sie stattdessen. In der
installierten Version zeigt der Knopf, ob es einen neueren Installer gibt.

Ohne Spiel ausprobieren: `start.bat --mock` spielt eine Schleife mit Testdaten ab (Start, Quantum-Sprung, Gefecht,
Scannen, Abbau, zu Fuß, Bodenfahrzeug).

---

## Im Spiel einschalten

**Options → Comms, FOIP, VR & Head Tracking**

| Einstellung | Wofür |
|---|---|
| **Game Telemetry = Yes** | Pflicht. Darunter steht die Passphrase, die das Dashboard einmal braucht. |
| **Game Telemetry Actions = Yes** | Nur für die Schalter (Energie & Steuerung, Abbau, Bergung, Waffen, Fracht). Ohne zeigt das Dashboard nur an. |

---

## Bedienung

### Aufbau und Ansichten

Was immer gleich ist, steht oben in der **Kopfzeile**: links der Pilot mit den Vitalwerten, rechts der Standort mit
Umgebung, Jurisdiktion, aUEC und CrimeStat. Ab etwa 1440 px Breite ist das eine Zeile, darunter rückt der Standort in
eine zweite.
Darunter liegt die **Seitenleiste** mit *Zu Fuß* und den Flug-Seiten *Kampf*, *Abbau*, *Bergung* und *Fracht*,
dann folgen drei Spalten:

| Spalte | Inhalt |
|---|---|
| **Vor Ort** | Auftrag, Ausrüstung, Raffinerie, Rohstoffe, Ereignisse |
| **Schiff** | Energie & Steuerung, Flug (mit Schilden und Rumpf), Quantum, Systeme, Tempo-Verlauf |
| **Situation** | was du gerade tust: Abbau, Bergung, Waffen, Fracht |

**Seiten:** Jede Seite hat ihre eigenen Kacheln und ihre eigene Anordnung. Das Dashboard wählt die Seite selbst:
- zu Fuß die Seite *Zu Fuß*;
- im Schiff die Seite zum Sitzmodus (Scan/Mining → *Abbau*, Bergung → *Bergung*, Waffen/Turm → *Kampf*). Wechselst du
  zurück in den Flugmodus, bleibt die Seite stehen;
- sonst die Seite, für die das Schiff gebaut ist (laut Star Citizen Wiki: Mining-, Bergungs-, Frachtschiff), und
  *Kampf* für alle anderen.

Ein Punkt am Reiter zeigt die vorgeschlagene Seite. Klickst du einen anderen Reiter an, bleibt diese Seite, bis du
ein- oder aussteigst oder auf **Automatisch** klickst. Die Kachel der aktuellen Situation leuchtet, und oben steht
z. B. „Im Flug · Kampf“. Eine Spalte ohne Inhalt klappt weg, die anderen werden breiter. In schmalen Fenstern rutscht
*Situation* unter die anderen Spalten.

**Schalterleiste:** Rechts am Rand stehen immer, von oben nach unten, **ATC** (Lande-/Startfreigabe), **Energie**,
**Triebwerke**, **Fahrwerk**, **VTOL**, **Licht**, **Restlicht** (Light Amplification) und **Türen** – mit großem Symbol und dem Zustand darunter. Das Symbol zeigt den Zustand mit: Fahrwerk aus- oder eingefahren, Türen offen oder zu, Licht mit oder ohne Strahl, Schloss offen oder zu, durchgestrichen für „aus“. Alle Schalter im Dashboard sind gleich große Tasten. Die
Leiste bleibt beim Scrollen stehen und gilt für alle Seiten. Ohne Schiff („kein Schiff“) oder wenn das Schiff etwas
nicht hat („n. v.“, z. B. VTOL), ist der Schalter ausgegraut. Sitzt du am Steuer eines Fahrzeugs, für das das Spiel keine Daten sendet (z. B. Greycat UTV), erkennt das Dashboard
das Fahrzeug am Sitz und zeigt Name und Bild. Die Tasten senden dann die Umschalt-Aktionen des Spiels („umschalten“),
weil der Zustand unbekannt ist; Tempo und Zustand fehlen, weil das Spiel sie nicht liefert.

Mit der **Pinnadel** oben an der Leiste legst du fest, ob sie immer da ist (angepinnt, Standard) oder sich außerhalb
eines Schiffs zu einem schmalen Streifen mit nur der Nadel zusammenklappt. Das gilt je Gerät. Auf dem Handy liegt die
Leiste unten am Bildschirm.

**Hersteller-Logo:** Im Schiff oder Fahrzeug steht oben in der Titelleiste das Logo des Herstellers in dessen Farbe. Das
Logo lädt der Browser aus dem deutschen Star Citizen Wiki (Kategorie „Logo (Unternehmen)“); ein Klick öffnet die Wiki-Seite.

**Ausrüstung:** Die Telemetrie kennt deine Ausrüstung nicht, die `Game.log` schon: Bei jedem Spawn und jedem Umziehen
schreibt das Spiel, was angelegt wird. Die Kachel zeigt diesen Stand („Stand 17:09“). Verbrauchte MedPens oder
weggeworfene Waffen verschwinden erst beim nächsten Umziehen oder Spawn, weil das Spiel nur Angelegtes meldet.
Munitionsstand und Zustand der Gegenstände stehen nirgends drin. Die Kachel ist auf der Seite *Zu Fuß* an und auf
den Flug-Seiten aus (über *Seite anpassen* einschaltbar).

**Raffinerie:** Das Abgeben eines Raffinerieauftrags schreibt das Spiel nirgends hin, wo das Dashboard es lesen kann.
Trag ihn deshalb beim Abgeben unter *+ Auftrag eintragen* ein: Ort (dein Standort ist vorausgefüllt), Inhalt und
die Dauer, die das Terminal zeigt (`4h 12m`, `1d 3h`, `4:12` oder Minuten). Das Dashboard zeigt dann Countdown und
Fertig-Zeit. Meldet das Spiel „Refinery Work Order has been Completed at …“ (`Game.log`), wird der passende Auftrag
an diesem Ort abgehakt (bei mehreren der, der am frühesten fällig ist); ist die Zeit um, gilt er auch ohne Meldung als
fertig. Fertigmeldungen, zu denen kein Auftrag eingetragen ist, stehen darunter. Mit ✕ nimmst du einen abgeholten
Auftrag aus der Liste. Die Liste liegt in der Bridge (`refinery.json`), PC und Tablets sehen also dieselbe. Die Kachel
ist auf *Zu Fuß* und *Abbau* an.

**Herstellerfarben:** Im Schiff übernimmt das Dashboard die Farbe der Cockpit-Bildschirme des Herstellers, z. B. Drake
bernstein, Argo gold, Anvil mint, RSI violett, Origin blauviolett, Aegis stahlblau. Zu Fuß und bei unbekannten
Herstellern bleibt es cyan. Warn- und Alarmfarben bleiben überall gleich. Über dem Bildschirm liegt eine leichte Schmutzschicht (Staub, Schmierer, Kratzer); Klicks gehen durch sie hindurch. Bei Drake-Schiffen und -Fahrzeugen hat sie am PC ein eigenes, staubigeres Aussehen.

Das Dashboard wechselt von selbst die Ansicht. Damit es beim Ein- und Aussteigen nicht flackert, wartet es dafür
0,8 s auf stabile Daten.

| Ansicht | Wann | Was zu sehen ist |
|---|---|---|
| **Flug** | an der Steuerung eines Raumschiffs | alle drei Spalten, Schalterleiste |
| **Fahrzeug** | Bodenfahrzeug, Gravlev, Boot; auch am Steuer von Fahrzeugen, für die das Spiel keine Daten sendet (z. B. Greycat UTV) | wie Flug, ohne Quantum |
| **Zu Fuß** | ohne Fahrzeug (auch EVA, Mitfahrer) | Vor Ort; Abbau, wenn es hier Handabbau gibt; Waffen, wenn vorhanden |
| **Menü** | Hauptmenü, Laden | Auftrag, Ereignisse |

![Zu Fuß](docs/bilder/dashboard-zu-fuss.webp)

### Auftrag

- Oben steht der **verfolgte Auftrag** mit aktuellem Ziel, Fortschritt und Zeitlimit. Die Beschreibung kommt aus dem
  Star Citizen Wiki, wenn es den Auftrag kennt.
- Die API liefert nur den verfolgten Auftrag. **Alle anderen angenommenen Aufträge** der laufenden Sitzung liest das
  Dashboard aus der `Game.log` des Spiels: Titel, Belohnungs-Tags (`[BP]` = möglicher Bauplan, XP), alle Ziele mit
  Häkchen.
- **Abgeschlossene, abgebrochene oder beendete Aufträge verschwinden** aus dem Dashboard, sobald die `Game.log` das
  meldet – auch wenn das Spiel sie noch eine Weile als „verfolgt“ sendet, und auch nach einem Neustart des Spiels
  (das Dashboard liest dafür die gesicherten Logs der letzten 24 Stunden mit). Ihre Erze zählen dann nicht mehr für den
  Signatur-Abgleich.
- Mit **‹ ›** oder den Schnellwahl-Knöpfen blätterst du durch die Aufträge. Früher verfolgte Aufträge merkt sich der
  Browser, aber nur bis zum nächsten Neustart des Spiels oder bis ihre Zeit abgelaufen ist. Verfolgst du einen
  Auftrag nach dem Neustart wieder, erscheint er wieder. Mit ✕ entfernst du einen gemerkten Auftrag sofort.
- Aktiv setzen geht nur im Spiel: *mobiGlas → Verträge → Auftrag wählen → Verfolgen*.

![Quantum-Sprung mit Auftrag](docs/bilder/dashboard-quantum.webp)

### Energie & Steuerung

Die Schalter lösen Spielaktionen aus, dafür muss *Game Telemetry Actions* eingeschaltet sein:
- in der **Schalterleiste** rechts: Lande-/Startfreigabe beim ATC, Energie gesamt, Triebwerke, Fahrwerk, VTOL, Licht, Türen
- in der Kachel: Schilde und Waffen, Flugbereit, Schloss, Quantum, NAV-Modus, Coupled und Ping

Jede Taste zeigt, was das Spiel meldet:

| Anzeige | Bedeutung |
|---|---|
| Lampe grün / rot | an / aus (bei allen Herstellern gleich) |
| Lampe blinkt, „fährt aus“, „wechselt“ | ist gerade dabei |
| keine Lampe | Das Spiel meldet für diese Funktion keinen Zustand (z. B. Gimbal, Staffelfeuer) |
| gestrichelt mit **?**, „unbekannt“ | Zustand unbekannt, z. B. weil die Verbindung weg ist |
| ausgegraut, „n. v.“ | Dieses Schiff oder dieser Sitz hat die Funktion nicht |
| „sende …“, „wartet …“ | Befehl ist unterwegs |
| rot, „keine Änderung“ oder „ging nicht“ | Der Befehl hat nichts bewirkt |

- Das Spiel nimmt Aktionen nur an, wenn sein Fenster aktiv ist und du im passenden Sitz sitzt. Deshalb holt das
  Dashboard das Spielfenster vor jeder Aktion kurz nach vorn. Am bequemsten bedienst du es vom Tablet oder Handy aus,
  siehe [Tablet oder Handy](#tablet-oder-handy).
- Selbstzerstörung und Schleudersitz sind gesperrt. CIG begrenzt die Zahl der Aktionen stark; sie sind für Eingaben
  des Spielers gedacht, nicht für Automatisierung.
- **Energie** steht bei Schiffen nur auf *an*, wenn auch die Triebwerke an sind. Ein abgeschaltetes Schiff meldet sein
  Kraftwerk weiter als *an*; das Dashboard zeigt dann *Standby*, und ein Druck schaltet beides ein.
- Das **Energiebudget** ist eingeklappt: Die Kopfzeile „Kraftwerk-Leistung“ zeigt die Segmente und bei Bedarf
  „⚠ Überlast“; ein Klick klappt es auf (der Zustand wird gemerkt). Es zeigt die Leistung des Kraftwerks und den Bedarf je System bei Volllast. Die Werte gelten für
  die Serienausstattung laut Wiki.
- Unter *Ausstattung* kannst du eigene Kraftwerke, Schildgeneratoren und Kühler eintragen; sie werden im Browser
  gespeichert.
- Die aktuelle Pip-Verteilung liefert die API nicht. Umverteilen geht nur im Spiel.

### Raketenwarnung

Sobald die Raketen-Warnleuchte des Schiffs angeht, erscheint oben ein großes rotes Banner, und der Bildschirmrand
pulsiert rot. Das gilt auf jeder Seite und auch auf dem Tablet.
- **Blinkt** die Leuchte im Spiel, steht da „RAKETE IM ANFLUG“; leuchtet sie dauerhaft, „RAKETENWARNUNG“.
- Darunter: verbleibende Flares und Störsender und wie lange die Warnung schon läuft.
- **Alarmton** alle knapp eine Sekunde, unabhängig vom Ton-Häkchen beim Abbau. „Ton aus“ im Banner schaltet ihn
  für diese Warnung stumm. Browser spielen Töne erst nach dem ersten Klick auf die Seite.
- Endet die Warnung, verschwindet alles von selbst.

> Die Telemetrie meldet nur die Warnleuchte: keine Entfernung, keine Richtung, keine Zahl der Raketen. Täuschkörper
> auslösen kann das Dashboard nicht; das Spiel bietet dafür keine Aktion an.

### Abbau: Signatur-Rechner, Scan-Ergebnis, Bruch-Rechner

**Signatur-Rechner.** Gib die Zahl ein, die beim Radar-Ping an einem Vorkommen steht. Das Dashboard rechnet aus,
welches Erz in welcher Anzahl dahintersteckt, z. B. *7770 = 2× Agricium*.
- Die Signatur eines Erzes ist überall gleich. Der Ort entscheidet nur, welche Erze vorkommen.
- Erze des aktuellen Orts stehen oben, die übrigen sind durchgestrichen („nicht an diesem Ort“).
- Im All fallen Hand- und ROC-Vorkommen weg.

**Scanwerte zum Auftrag.** Nennt ein Mining-Auftrag ein Erz (im Titel, in den Zielen oder in der Wiki-Beschreibung),
zeigt die Auftragskarte die **gültigen Scanwerte** dafür: die Signatur des Erzes mal 1, 2, 3 … Steine, z. B. für
Quantanium 3.170 · 6.340 · 9.510 … Dazu steht, ob das Erz am aktuellen Ort vorkommt.
- Passt die gerade eingegebene oder gelesene RS-Zahl, ist der Wert markiert, und im Signatur-Rechner steht das Erz
  mit dem Zeichen **Auftrag** ganz oben.
- Im Scan-Ergebnis ist das gesuchte Erz in der Zusammensetzung hervorgehoben.
- Nennt der Auftrag den Wert selbst, z. B. „Mine Iron (RS 4270)“, gilt genau dieser. Das Spiel meldet immer nur das
  aktuelle Ziel; das Dashboard merkt sich jedes Ziel mit RS-Wert (12 Stunden je Auftrag). So bleiben z. B. Iron und
  Aluminium beide in der Liste, auch wenn das Spiel gerade nur eins davon zeigt.
- Passt ein gelesener oder eingegebener Wert zum Auftrag, **blinkt es grün**: die Zeile des Erzes mit seinem Zielwert
  in der Auftragskarte, das aktuelle Ziel, die Abbau-Kachel und die Trefferzeile, dazu „✓ Passt zum Auftrag: 2× Iron“.
- **Ton** (Häkchen neben Auto-Lesen, anfangs an): ein kurzer Ping bei jedem neu gelesenen Scanwert, eine laute
  Tonfolge, wenn er zum Auftrag passt. Browser spielen Töne erst nach dem ersten Klick auf die Seite.
- Auto-Lesen bevorzugt Werte, die zum Auftrag passen: Stehen mehrere Zahlen im Bild, wird zuerst die passende gelesen,
  und ein passender Wert wird nicht von einem neueren unpassenden verdrängt.
- **Fundorte:** Unter jedem Erz stehen die besten Fundorte im System, in dem du gerade bist (mit Anteil unter den
  Erzen dieser Abbauart dort), und wie viele Fundorte die anderen Systeme haben. Gibt es das Erz in deinem System nicht,
  steht das gelb da, mit Orten in anderen Systemen. Beispiel: Aluminium gibt es in Nyx im Keeger Belt, nicht im
  Glaciem Ring. Die Daten stammen aus dem Star Citizen Wiki (alle 232 Orte mit Rohstoffen) und werden wöchentlich erneuert.
- **Mehrere Aufträge:** Die Erze aller angenommenen Aufträge zählen, nicht nur die des angezeigten. Die der anderen
  stehen unter „Andere angenommene Aufträge“; ein Klick auf den Titel zeigt diesen Auftrag. Passt ein Wert zu einem
  anderen Auftrag, blinkt und klingt es genauso, und der Hinweis nennt den Auftrag.
- Ein passender Wert heißt nur „kann es sein“: Mehrere Erze haben ähnliche Signaturen. Sicher ist es erst nach dem Scan.

**Gezielt suchen, auch ohne Auftrag.** Über dem Eingabefeld stehen die Tasten **S A B C D**. Jede wählt alle Erze einer
Stufe aus, ein zweiter Druck nimmt sie wieder heraus. **Auswahl** öffnet die Liste aller Erze und Edelsteine; dort
lassen sich auch einzelne an- und abwählen, und Erze des aktuellen Orts sind mit „● hier“ markiert.
- Die Stufen sind die Seltenheit im Spiel laut Star Citizen Wiki: S = legendär, A = episch, B = selten,
  C = ungewöhnlich, D = gewöhnlich.
- Passt ein Scanwert zur Auswahl, blinkt und klingt es wie beim Auftrag, mit „✓ Gesucht: 2× Stileron“. Passt er auch
  zum Auftrag, zählt der Auftrag. Im Scan-Ergebnis sind die gesuchten Erze hervorgehoben.
- Ohne Eingabe stehen die Werte der ersten sechs gesuchten Signaturen da.
- Die Auswahl bleibt gespeichert, für jedes Gerät getrennt.

**Auto-Lesen** (Häkchen am Signatur-Rechner, anfangs an; abschalten mit dem Häkchen). Das Dashboard liest beim Scannen mit der Texterkennung von
Windows vom Bildschirm:

| Was | Woher | Ergebnis |
|---|---|---|
| **RS-Zahl** | weiße Zahl am gescannten Objekt nahe dem Fadenkreuz, oder die Zahl unter dem Radar-Bildschirm im Cockpit (z. B. Drake Golem) | wird in den Signatur-Rechner eingetragen |
| **Masse** | Feld *SCAN RESULTS / Scan-Ergebnisse* | in kg |
| **Widerstand** | ebenda | in %. **Rot** heißt: dein Laser erhöht ihn; **grün**: dein Laser senkt ihn (der Laser ist bereits eingerechnet) |
| **Instabilität** | ebenda | Zahl, wie im Spiel |
| **Laser-Modifikator** | ebenda, wenn das HUD ihn vor den Wert schreibt (z. B. „+24 % 7 %“ in der Golem) | klein neben Widerstand und Instabilität |
| **Schwierigkeit** | der Balken darunter (EASY … IMPOSSIBLE) | als Schild „leicht“ … „unmöglich“ am Stein und im Bruch-Rechner zum Vergleich |
| **Name und Zusammensetzung** | ebenda, wenn lesbar | Gestein und Anteile in %; mit **Qualität** (Q 665) und der Menge des Vorkommens in SCU, wenn das HUD sie zeigt |
| **Laderaum** | unter dem Scan-Ergebnis, wenn das HUD ihn zeigt (z. B. Golem) | belegt / gesamt in SCU mit Balken, und was drin ist, mit Qualität |

So arbeitet das Auto-Lesen:
- Ein Wert gilt erst, wenn er **zweimal gleich** gelesen wurde. Eine RS-Zahl muss außerdem zu einer Erz-Signatur passen.
- Verschwindet das Scan-Ergebnis, bleibt der letzte Stein abgeblendet stehen, mit seinem Alter („vor 31 s“).
- Englische und deutsche Spieltexte werden erkannt.
- Steht vor dem Wert der Modifikator des Lasers und dahinter ein Pfeil (Golem-HUD), wird die Zeile in Blöcke
  zerlegt und jeder Block einzeln gelesen; als Wert gilt die Zahl, die rechtsbündig unter der Masse steht.
- Zusammensetzung mit Qualität und der Laderaum sind langsamer zu lesen (etwa 1 s) und werden nur bei einem neuen
  Stein und alle paar Sekunden gelesen. Erznamen werden mit der Liste der bekannten Erze abgeglichen.

Voraussetzungen für das Auto-Lesen:
- Star Citizen läuft im Modus **Rahmenlos** oder **Fenster**. Bei exklusivem Vollbild sieht Windows nur Schwarz.
- Das Spielfenster ist im Vordergrund, und du sitzt in einem Fahrzeug.
- Eine Dashboard-Seite mit Häkchen ist offen. Schließt du sie, hört das Lesen nach wenigen Sekunden auf.

> Das Scan-Feld ist an echten Bildern eines bernsteinfarbenen HUDs geprüft (3440 × 1440), andere
> Auflösungen mit umgerechneten Bildern (900p bis 4K; ab 1080p zuverlässig), andere HUDs nur an nachgebauten Testbildern. Sieht das HUD in deinem Schiff anders aus und wird nichts
> erkannt, zeigt die Statuszeile z. B. „Scan-Ergebnis halb gelesen“. Ein Screenshot davon hilft beim Anpassen.

**Bruch-Rechner.** Sagt, ob deine Laser einen Stein knacken, und mit wie viel Prozent Laserleistung.
- **Masse** und **Widerstand** kommen aus dem gelesenen Scan-Ergebnis. Ohne Auto-Lesen trägst du sie von Hand ein.
- **Ergebnis:** „Reicht – Laser auf ≥ 57 %“ (grün), „Knapp“ (gelb, ab 85 % der Leistung), „Zu schwach – braucht 137 %“
  (rot) oder „Nicht zu knacken“ (Widerstand 100 % und mehr). Der Balken zeigt den Anteil der Laserleistung.
- **Mehrere Laserköpfe** (MOLE): Der Rechner nennt, wie viele Laser gemeinsam nötig sind („Reicht – 2 Laser zusammen“).
- **Tipps**, wenn es nicht reicht: was die aktiven Module bringen würden („Mit Surge aktiv: 92 %“) und welches Gadget auf
  dem Stein am meisten hilft („Gadget Sabir (−50 % Widerstand): 88 %“).
- **Aktive Module:** Drückst du im Dashboard eine Modul-Taste, rechnet der Rechner das Modul für seine Laufzeit mit ein
  („Läuft: Surge 15 s“). Was du im Spiel selbst auslöst, sieht er nicht.
- **Laser & Module** (aufklappbar): Das Spiel meldet nicht, was verbaut ist. Vorbelegt ist die Werksausstattung des
  Schiffs laut Star Citizen Wiki (Prospector: Arbor MH1, MOLE: 3× Arbor MH2, Golem: Pitman). Stell Laserkopf, Module und
  Gadget ein; das gilt für dieses Schiff und landet auch auf den Modul-Tasten. „Zurück auf Werk“ löscht die eigene Einstellung.
- Ist der Widerstand im Scan **farbig**, hat das Spiel den Laser schon eingerechnet; dann rechnet der Rechner ihn nicht
  noch einmal drauf.

> Die Rechnung ist eine Schätzung nach dem Modell der Community (wie im *Breakability Chart* von mort13):
> benötigte Leistung = 0,2 × Masse ÷ (1 − Widerstand × Widerstandsfaktor). Laserleistung und Modifikatoren stammen aus
> dem Star Citizen Wiki. Die Instabilität geht nicht ein; der Rechner zeigt nur, wie Laser und Module sie verändern.

### Seiten anpassen, Sprache, Einheiten

Jede Seite (*Zu Fuß*, *Kampf*, *Abbau*, *Bergung*, *Fracht*) lässt sich einzeln einrichten:
- **Kacheln ein- und ausblenden:** *Seite anpassen* (rechts über den Spalten) öffnet die Liste der Kacheln dieser
  Seite. Ein Klick blendet eine Kachel aus (durchgestrichen) oder wieder ein. *Fertig* schließt die Liste.
- **Kacheln verschieben:** an der Titelzeile ziehen, mit Maus oder Finger.
  - Lässt du eine Kachel auf einer anderen fallen, landet sie davor oder dahinter.
  - Eine Kachel lässt sich auch in eine andere Spalte ziehen; auf die freie Fläche unter einer Spalte gezogen, landet sie am Ende.
  - Am Fensterrand scrollt die Seite mit.
- *Seite zurücksetzen* (in der Liste) stellt den Standard der Seite wieder her.
- Gespeichert wird im Browser des Geräts. Der PC und jedes Tablet oder Handy haben also ihre eigene Einrichtung,
  z. B. am PC alles und auf dem Tablet nur Auftrag und Abbau.
- Eine Anordnung aus älteren Versionen ist der Ausgangspunkt für alle Seiten.
- **Sprache:** Deutsch oder Englisch über die Flaggen oben rechts. Texte, die das Spiel selbst liefert (z. B. Missionsziele),
  bleiben in der Spielsprache.
- **Tempo:** Ein Klick auf die Einheit schaltet zwischen km/h und m/s um.

![Englische Oberfläche](docs/bilder/dashboard-englisch.webp)

### Tablet oder Handy

Das Dashboard lässt sich auf einem Tablet oder Handy im selben WLAN öffnen. Dann bleibt das Spiel am PC im Vordergrund
und die Maus im Spiel; die Schalter funktionieren vom Tablet aus genauso.

1. Am PC unten rechts auf **Tablet** klicken und *Dashboard im Heimnetz freigeben* einschalten.
2. Fragt Windows nach der Firewall: **Private Netzwerke** erlauben.
3. Den **QR-Code** mit der Kamera des Tablets scannen. Danach geht es auch ohne Code unter der angezeigten Adresse
   (z. B. `http://192.168.1.20:8742/`).

- Hinein kommen nur Geräte, die den QR-Code gescannt haben: Er enthält einen Schlüssel, den sich das Gerät merkt.
  Andere Geräte im Netz sehen nur „Kein Zugang“.
- **Neuer Schlüssel** sperrt alle bisherigen Geräte aus.
- Passphrase und Tablet-Schalter lassen sich nur am PC ändern.
- Die Freigabe bleibt nach einem Neustart an, bis du sie ausschaltest. Der Knopf *Tablet* ist grün, solange sie an ist.
- Reißt die Verbindung ab, verbindet sich das Tablet von selbst neu.

**Tablet-Layout.** Tablets im Querformat (ab 960 px Breite) bekommen automatisch ein eigenes Layout, optimiert für
**10 Zoll** (1280 × 800, z. B. Samsung Galaxy Tab A 10.1). Auf deutlich kleineren Tablets können Beschriftungen abgeschnitten sein. Es ist aufgebaut wie ein Cockpit: in der Mitte ein Bildschirm, ringsum feste Tasten.

- **Bildschirm:** zeigt nur, was in der Phase zählt, so groß wie möglich. Der Auftrag steht immer oben links.
- **Rahmen:** eine durchgehende Metallplatte, der Bildschirm ist der Ausschnitt darin. Oben sitzt über jeder Karte ein LCD.
- **LCD links:** immer die Gesundheit, daneben der Sauerstoff. Wird ein anderer Wert kritisch (Hunger, Durst, Körpertemperatur,
  Puls, Rausch, Strahlung), zeigt das zweite Feld ihn rot und blinkend; mehrere wechseln sich ab.
- **LCD rechts:** der Ort mit Jurisdiktion und Waffenstillstand, dazu Außentemperatur, Strahlung, Atemluft und Schwerkraft.
  Warnungen stehen hell auf dunkel.
- **Links außen:** zehn LEDs für den Schild, je 10 %. Sieben blaue, die letzten drei rot; unter 30 % blinken die roten.
  Dunkel heißt: Schild aus oder keine Daten.
- **Tasten links:** die Bildschirme der Aufgabe, beim Abbau etwa *Suchen*, *Brechen* und *Laderaum*. *Auto* wählt den
  passenden selbst. Tippst du einen an, bleibt er stehen, bis du wieder *Auto* drückst. Blinkt eine andere Taste gelb,
  würde *Auto* gerade dorthin wechseln. *Aufgabe* wechselt zwischen Zu Fuß, Kampf, Abbau, Bergung und Fracht; dort liegen
  auch *Bildschirm anpassen* und *Ansicht & App* (*Automatisch*, *Desktop* oder *Tablet* je Gerät).
- **Tasten unten:** die Schalter zum Bildschirm. Zu Fuß sind es neun Emotes (Winken, Salut, Ja, Nein …); alle 34 zeigt der
  Bildschirm *Emotes*. **Tasten rechts:** die Schiffsfunktionen, immer gleich.
- **Quantum-Sprung:** *Auto* zeigt währenddessen den Bildschirm *Quantum* und danach wieder den passenden.
  Auch ein festgehaltener *Flug* macht so lange Platz.
- Langes Tippen auf eine Taste oder einen Wert erklärt, was er bedeutet.

Beim Abbau schaltet *Auto* so um: Mining-Modus oder ein Stein im Scan → *Brechen*. Scan-Modus, eine neue Radar-Signatur
oder 45 Sekunden ohne Stein → *Suchen*. Stein und Signatur erkennt es nur mit eingeschaltetem *Auto-Lesen*.

![Tablet-Layout im Kampf](docs/bilder/tablet-kampf.webp)

**Als App, Display bleibt an.** Android erlaubt beides nur auf einer sicheren Seite (https). Deshalb stellt das
Dashboard ein eigenes Zertifikat aus, das du einmal auf dem Tablet installierst:

1. Am Tablet *Aufgabe → Ansicht & App* öffnen und **Zertifikat laden** antippen.
2. Die Datei öffnen und als Verwendung **VPN und Apps** wählen. Android verlangt dafür eine Displaysperre (PIN oder
   Muster). Der SHA-256-Fingerabdruck muss mit dem am PC (Knopf *Tablet*) übereinstimmen.
3. **Sichere Seite öffnen** antippen.
4. Dort unter *Aufgabe → Ansicht & App* auf **Installieren** tippen, oder im Chrome-Menü *App installieren*.

- Das Zertifikat gilt nur für Adressen im Heimnetz. Sein geheimer Schlüssel bleibt auf deinem PC
  (`%LOCALAPPDATA%\SC-Telemetrie\tls`).
- Gib dem PC im Router eine **feste IP-Adresse**. Ändert sie sich, musst du den QR-Code neu scannen und die App neu
  installieren; das Zertifikat bleibt gültig.
- Ohne Zertifikat geht alles andere trotzdem, auch das Vollbild (*Aufgabe → Ansicht & App → Vollbild*).

---

## Datenschutz

- Das Dashboard läuft **nur auf deinem PC** (http://localhost:8742). Von anderen Geräten aus ist es nur erreichbar,
  wenn du den [Tablet-Zugang](#tablet-oder-handy) einschaltest – und dann nur mit dem Schlüssel aus dem QR-Code.
- Die **Passphrase** bleibt auf deinem PC und wird nie verschickt.
- An das Wiki ([api.star-citizen.wiki](https://api.star-citizen.wiki), [starcitizen.tools](https://starcitizen.tools))
  gehen nur Namen und IDs aus dem Spiel:
  - Missions-ID und -Titel
  - Orts-, Fahrzeug-, Klassen- und Jurisdiktionsnamen
  - Bauteilnamen

  Nicht dabei sind dein Spielername und deine Werte.
- Die **Game.log** wird nur gelesen, nie verändert und nie verschickt.
- **Auto-Lesen** wertet das Bild im Speicher aus und verwirft es sofort. Es wird nichts gespeichert und nichts verschickt.
  Ohne Häkchen wird nichts gelesen.

---

## Häufige Probleme

| Problem | Lösung |
|---|---|
| „Nicht verbunden“ | Spiel läuft? *Game Telemetry = Yes*? Passphrase richtig (sie ändert sich, wenn du sie im Spiel neu erzeugst)? |
| Schalter tun nichts | *Game Telemetry Actions = Yes* einschalten und im passenden Sitz sitzen |
| Keine Auftragsliste | Die `Game.log` wurde nicht gefunden: Bridge mit `--game-log "D:\…\StarCitizen\LIVE\Game.log"` starten |
| Auto-Lesen: „wartet – Spielfenster nicht im Vordergrund“ | Ins Spiel klicken. Gelesen wird nur, wenn Star Citizen vorne ist |
| Auto-Lesen findet nichts | Spiel auf *Rahmenlos* oder *Fenster* stellen; HUD-Helligkeit nicht zu niedrig |
| Nach einem Patch fehlen Werte | Die API ist zwischen Patches nicht abwärtskompatibel, siehe [Entwicklung → Nach einem Patch](docs/ENTWICKLUNG.md#nach-einem-patch) |

---

## Datenquellen und Lizenzen

- **Telemetrie:** offizielle Star Citizen Game Telemetry API. `proto/` enthält die unveränderten Proto-Dateien aus dem
  [Star Citizen SDK](https://github.com/cig-oss/starcitizen-sdk) unter den Star Citizen Developer Terms
  (`proto/LICENSE-StarCitizen-Developer-Terms.txt`, `proto/NOTICE.txt`).
- **Missionen, Orte, Rohstoffe, Fahrzeuge, Bauteile:** [Star Citizen Wiki API](https://api.star-citizen.wiki).
  `web/signatures.json` ist ein mitgelieferter Auszug der Erz-Signaturen.
- **Fahrzeugbilder und Fraktionslogos:** werden zur Laufzeit von [starcitizen.tools](https://starcitizen.tools) geladen
  und sind nicht im Projekt enthalten. Bilder © Cloud Imperium Games.
- **Icons und Optik:** eigene SVG-Icons im Holo-Stil. Spiel-Icons und Logos sind nicht enthalten, denn CIGs
  Entwicklerbedingungen erlauben sie nicht.
- CIG-Regeln: Das Dashboard automatisiert kein Gameplay und verschafft keinen unfairen Vorteil.

---

This project is unofficial and independent. It is neither endorsed nor supported by Roberts Space Industries or Cloud Imperium Games.
