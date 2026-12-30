# Relink – Medien in DaVinci Resolve wieder verknüpfen

Relink zeigt auf einen Blick, welche Clips eines Resolve-Projekts offline sind, findet die
verschobenen Dateien und verknüpft sie wieder – eine einzelne oder viele auf einmal.
Es ist für den Fall gebaut, in dem Resolves eigenes Relink versagt: Dateien, die in einen
Unterordner verschoben wurden.

Geschrieben in [Blood](https://github.com/anomalyco/blood); ein kleiner Python-Adapter
spricht mit Resolve.

## Was es tut

- **Offline-Liste:** Das Tool prüft die Festplatte selbst, weil Resolves „Online Status“
  ein zwischengespeicherter Wert ist, der auch nach dem Verschieben „Online“ bleibt.
- **Suche ohne Ordnerwahl:** Gefunden wird immer dort, wo die Datei zuletzt lag, samt
  Unterordnern. Ein zusätzlich gewählter Suchordner kommt dazu; die zuletzt genutzten
  Ordner stehen als Schnellwahl bereit.
- **Sichere Zuordnung:** Automatisch verknüpft wird nur eine Datei mit identischem
  Namen, wenn sie eindeutig ist. Gleichnamige Dateien an mehreren Orten oder umbenannte
  Dateien wählt man per Klick.
- **Alle Eigenschaften bleiben:** Namen, Flaggen, Marker, Timeline-Positionen, Versionen
  und Fusion-Kompositionen überstehen das Verknüpfen.
- **Undo-Log:** Jede Änderung wird mit alter und neuer Position festgehalten.

## Voraussetzungen

- **DaVinci Resolve** mit eingeschaltetem externem Scripting
  (Einstellungen → System → Allgemein → Externes Scripting). Python bringt Resolve mit.
- **Blood 0.0.28**, im Pfad: <https://blood-lang.org> (`curl -fsSL https://blood-lang.org/install.sh | sh`).
  Das Projekt legt diese Version in `package.blood` fest.
- **Für das Fenster unter Linux:** Clang 19 oder neuer, ein Vulkan-Treiber und die
  Entwicklungspakete für Wayland, XCB, xkbcommon, FreeType, HarfBuzz und Fontconfig.
  Dazu `wgpu-native` in Version 29.0.1.1 in Systempfaden: aus dem Release-Archiv
  `wgpu-linux-x86_64-release.zip` (<https://github.com/gfx-rs/wgpu-native>) die Header
  `webgpu.h` und `wgpu.h` nach `/usr/local/include/webgpu/` und `libwgpu_native.so` nach
  `/usr/local/lib/` kopieren, danach `sudo ldconfig`.

## Bauen und starten

```sh
blood build -o relink
./relink            # Fenster, aus dem Projektordner heraus
```

Resolve muss laufen und das Projekt offen sein.

### Aus Resolves Menü heraus

`resolve/Relink.py` legt unter **Workspace → Scripts → Relink** einen Eintrag an, der das
Fenster öffnet:

1. In `resolve/Relink.py` bei `PROJECT` den Ordner dieses Projekts eintragen.
2. Einen Link auf die Datei in Resolves Skriptordner legen, hier für Linux:
   ```sh
   mkdir -p ~/.local/share/DaVinciResolve/Fusion/Scripts/Utility
   ln -s "$PWD/resolve/Relink.py" ~/.local/share/DaVinciResolve/Fusion/Scripts/Utility/
   ```
   macOS: `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/`
   · Windows: `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\`
3. Resolve neu starten; es liest den Ordner nur beim Start ein.

## Bedienung

Das Fenster listet jeden fehlenden Clip mit seinem alten Ordner und dem Fund. Alle Zeilen
sind vorausgewählt. Die Taste **„n Clips verknüpfen“** zeigt durch die Zahl, was sie tun
wird; eine Zeile lässt sich per Häkchen herausnehmen, das Häkchen in der Kopfzeile
nimmt alle heraus oder wählt alle aus. Was nicht zugeordnet werden kann, bleibt stehen
und wird in der Ergebniszeile genannt.

| Fund | Bedeutung |
|---|---|
| `→ test/DSC_1694.R3D` | eindeutiger Treffer, wird verknüpft |
| `2 Treffer – bitte wählen` | gleicher Name an mehreren Orten, Kandidaten anklicken |
| `nichts Gleichnamiges; ähnlich: …` | umbenannte Datei als Vorschlag, nur per Klick |
| `nicht gefunden` | anderer Suchordner nötig |

## Kommandozeile

| Befehl | Wirkung |
|---|---|
| `relink` | Fenster öffnen |
| `relink ping` | Verbindung zu Resolve prüfen |
| `relink list [--offline]` | Clips des offenen Projekts auflisten |
| `relink match [ORDNER]` | fehlende Clips suchen: im Ordner und dort, wo sie zuletzt lagen |
| `relink apply [ORDNER]` | eindeutige Treffer verknüpfen (`--dry-run` zeigt nur) |
| `relink log` | Undo-Log zeigen |
| `relink bridge` | Python und Adapter anzeigen |

Das Programm sucht seinen Adapter (`bridge/resolve_bridge.py`) im Arbeitsverzeichnis,
also aus dem Projektordner starten oder `RELINK_BRIDGE` setzen.

Einstellungen und Logs liegen unter Linux in `~/.local/state/relink`
(`settings.json`, `undo.jsonl`, `launcher.log`), auf macOS in
`~/Library/Application Support/Relink`, auf Windows in `%LOCALAPPDATA%\Relink\State`.

## Aufbau

| Datei | Rolle |
|---|---|
| `main.blood` | Einstieg: Fenster oder Kommandozeile |
| `src/model.blood` | Clip und die JSON-Form des Adapter-Protokolls |
| `src/bridge.blood` | Python-Prozess starten, Anfrage, Antwort, Fehlermeldungen |
| `src/names.blood` | Dateinamen zerlegen, Sequenz-Schreibweise, Ähnlichkeit |
| `src/scan.blood` | Ordner rekursiv lesen und indizieren |
| `src/matcher.blood` | Vorschlag je Clip |
| `src/plan.blood` | Vorschläge zu Resolve-Aufrufen bündeln |
| `src/state.blood`, `src/view.blood` | Fensterlogik und Darstellung |
| `src/store.blood` | gemerkte Ordner und Undo-Log |
| `src/platform.blood` | Resolve- und Python-Pfade je Betriebssystem |
| `bridge/resolve_bridge.py` | die Aufrufe an Resolve |
| `resolve/Relink.py` | der Menü-Eintrag in Resolve |

## Entwickeln

```sh
blood check
blood test          # 47 Tests, darunter ein Fenster ohne Bildschirm
blood lint
python3 -I bridge/resolve_bridge.py --selftest
```

Ein Live-Test gegen das laufende Resolve verknüpft einen Clip des offenen Projekts und
läuft nur mit `RELINK_LIVE=1`; `RELINK_LIVE_FOLDER` fügt einen Suchordner hinzu:

```sh
RELINK_LIVE=1 blood test src/view.blood
```

Jeder Push nach GitHub löst `.github/workflows/check.yml` aus: Check, Tests, Lint und der
Selbsttest des Adapters.

## Bekannte Grenzen

- Getestet ist nur Linux (Resolve Studio 21.2). Windows und macOS sind vorbereitet, aber
  ungetestet.
- Resolve bietet keinen Auslöser für „Projekt geöffnet“; das Tool wird über das Menü
  gestartet.
- Das Tool speichert das Resolve-Projekt nie.
- Das Undo-Log wird nur geschrieben und angezeigt; einen Rückgängig-Knopf gibt es nicht.
