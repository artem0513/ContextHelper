# Install

ContextHelper is built for Windows 10/11 (x64) and macOS 14 or later on Apple silicon (arm64). The installers
are on the GitHub Releases page of the repository: `ContextHelper-Setup-<version>.exe` for Windows and
`ContextHelper-<version>-arm64.dmg` for macOS. Neither is code-signed, so the first start needs one extra click
(see below).

## Before you start
1. **Claude Code CLI**, installed and logged in with your subscription: run `claude` once in a terminal and
   log in. ContextHelper does not use an Anthropic API key. It looks for `claude` on `PATH` and in the usual
   install folders:
   - Windows: `%USERPROFILE%\.local\bin\claude.exe`, `%APPDATA%\npm\claude.cmd`
   - macOS: `~/.local/bin/claude`, `~/.claude/local/claude`, `/opt/homebrew/bin/claude`,
     `/usr/local/bin/claude`, `~/.npm-global/bin/claude`

   An app started from Finder does not get your shell `PATH`, so on macOS `claude` must be in one of these
   folders. The native Claude Code installer puts it in `~/.local/bin`; an npm install under nvm is not found
   (and needs `node`, which a Finder app does not see), so use the native installer there. If `claude` is
   not found, the setup window says so on the first start (see [First start](#first-start)), and the meeting
   card says "Claude Code CLI (claude) was not found" as soon as Prepare or the first hint needs it.
2. **OpenAI API key** for speech recognition. The setup window asks for it on the first start and saves it
   to `~/.contexthelper/secrets.env` (Windows: `%USERPROFILE%\.contexthelper\secrets.env`). You can also
   write that file yourself, with one line:
   ```
   OPENAI_API_KEY=sk-...
   ```
   An `OPENAI_API_KEY` environment variable wins over the file. Without a key the window opens and says so;
   Prepare works, Start does not.
3. Headphones. With speakers the microphone also hears the other side.

## Windows
1. Download `ContextHelper-Setup-<version>.exe` and run it.
2. SmartScreen says "Windows protected your PC" because the installer is not signed: click **More info**,
   then **Run anyway**.
3. The installer needs no administrator rights. It installs for the current user into
   `%LOCALAPPDATA%\Programs\ContextHelper`, adds a Start Menu shortcut and, if you tick it, a desktop shortcut.
4. The other side of the call is the sound of your default output device (speaker loopback). Nothing else
   to set up.

Silent install, for example from a script: `ContextHelper-Setup-<version>.exe /VERYSILENT /SUPPRESSMSGBOXES`.

## macOS
1. Download `ContextHelper-<version>-arm64.dmg`, open it and drag **ContextHelper** to **Applications**.
2. First start. The app is not signed or notarized, so macOS blocks a plain double-click:
   - macOS 14: Control-click (or right-click) ContextHelper in Applications, choose **Open**, then **Open**
     again.
   - macOS 15 and later: double-click it once, close the warning, open **System Settings → Privacy &
     Security**, scroll down and click **Open Anyway**.
   - Or, in Terminal, remove the download quarantine once:
     ```
     xattr -dr com.apple.quarantine /Applications/ContextHelper.app
     ```
3. **Microphone permission.** On the first Start macOS asks whether ContextHelper may use the microphone.
   Allow it. Without it both channels record silence. To change it later: **System Settings → Privacy &
   Security → Microphone → ContextHelper**.
4. **Screen Recording permission**, only for the **Screenshot** button of the meeting card. Without it macOS
   gives the app a blank picture (the card then says the screenshot came back blank) or only the desktop
   background without the windows. Turn it on in **System Settings → Privacy & Security → Screen
   Recording**: add or tick ContextHelper, then quit and start the app again. Pasting a copied image
   (Cmd+Shift+Ctrl+4, then Cmd+V) and dropping image files on the card work without this permission.
5. Set up BlackHole for the other side of the call (next section).
6. Hotkeys are not global on macOS: they work while the ContextHelper window is focused. In the hotkey
   settings `ctrl` means Command (⌘), `alt` Option (⌥) and `win` Control (⌃); the status bar shows the keys
   as macOS writes them.

## BlackHole on macOS (the other side of the call)
macOS cannot record what you hear directly. BlackHole is a free virtual audio device: the call app plays into
it, and ContextHelper reads it as an input. ContextHelper uses the first input device whose name contains
"BlackHole" as "them". If there is none, Start stops with "no input device matches 'BlackHole'".

1. Install **BlackHole 2ch**: `brew install blackhole-2ch`, or the installer from
   <https://existential.audio/blackhole/>. If it does not appear as a device, restart the Mac.
2. Open **Audio MIDI Setup** (Applications → Utilities). Click **+** at the bottom left and choose
   **Create Multi-Output Device**.
3. In the new device tick your speakers or headphones **and** BlackHole 2ch. Choose your speakers or
   headphones as the **Primary Device** and turn on **Drift Correction** for BlackHole 2ch. You can rename the
   device, for example to "Call + BlackHole".
4. During a call select this Multi-Output Device as the output: in **System Settings → Sound → Output**, or
   Option-click the sound icon in the menu bar, or in the speaker setting of the call app. You still hear the
   call, and BlackHole gets a copy. The volume keys do not change a Multi-Output Device; set the volume in the
   call app.
5. Keep your real microphone as the input, in System Settings and in the call app. Do not select BlackHole as
   the input: ContextHelper reads the default input as "me", and refuses to start when "me" and "them" are
   the same device.

After the call you can switch the output back to your speakers or headphones.

## First start
Before the main window opens, a setup window asks for three things.

1. **OpenAI key.** It is used only for speech recognition (`gpt-transcribe`). The assistant uses your own
   Claude subscription through Claude Code and needs no API key. Paste the key; **Show** shows it.
   **Check** asks OpenAI whether it accepts the key (this needs internet) and shows "Key OK", "Key
   rejected" or "No connection". The link opens the OpenAI API keys page. If `OPENAI_API_KEY` is set in
   the environment, the window says so. That key is used, so you can leave the field empty. You can also go
   on without any key: the main window opens, Prepare works, and Start stays off and says why.
2. **Assistant.** Claude Code; Codex comes later. The window looks for the `claude` CLI and shows its path
   and version. It also asks `claude auth status` whether you are signed in with a Claude subscription. This
   does not start a model. If `claude` is missing, the window links to the Claude Code install guide. Install
   it, sign in by running `claude` once in a terminal, then press **Check again**.
3. **Your name.** Enter it once in the spelling you use, for example `Artem` or `Артем`. ContextHelper uses
   familiar spellings and nicknames for the red "You are being asked" alert. For names it does not recognize,
   it can ask an assistant for variants in the background using the entered name alone. It saves the result
   on this computer and keeps any names you entered in an earlier version.

**Finish** saves the key to `secrets.env` and keeps the other lines of that file. On macOS the file is then
readable only by you. The assistant goes to `settings.json` as `engine`, and the names as `my_names`. The
other settings in that file do not change. Then the main window opens with the sessions of the chosen
assistant. **Cancel** opens the main window and saves nothing.

The setup window opens at each start until an assistant is chosen and an OpenAI key is found, in the file
or in the environment. To change something later, press **Settings…** at the top of the Setup tab. A new
key works at once; you do not need to restart. `--self-test` never opens the setup window.

## Choosing devices
Two optional settings in `~/.contexthelper/settings.json` pick an input device by part of its name
(case does not matter):

```json
{
  "mic_device": "",
  "them_device": ""
}
```

- `mic_device`: your microphone. Empty: the system default input.
- `them_device`: the other side. Empty: on Windows the loopback of the default output device, on macOS the
  first "BlackHole" input. Examples: `"BlackHole 16ch"` on macOS; on Windows the name of an output device
  (its sound is captured by loopback) or of a virtual cable input such as `"CABLE Output"`.

When a name matches no device, Start says so and lists the inputs it found.

## Where files live
- Settings, key and meetings: `~/.contexthelper/` (Windows: `%USERPROFILE%\.contexthelper\`)
  - `settings.json`: settings (all optional)
  - `secrets.env`: the OpenAI key
  - `forks.txt`: ids of the read-only forks this app created (they are hidden in the session list)
  - `meetings/<yyyy-mm-dd_hhmm>_<name>/`: `transcript.md`, `brief.md`, `glossary.json`, `summary.md`,
    `usage.json`, `false_alarms.jsonl`, `screenshots/` (images sent from the note field)
- The forks themselves are Claude Code sessions in Claude Code's own folder, `~/.claude/projects/`.
- The app: Windows `%LOCALAPPDATA%\Programs\ContextHelper`, macOS `/Applications/ContextHelper.app`.

## Check an installation
The app can check itself without network, `claude` or a key:

- Windows: `"%LOCALAPPDATA%\Programs\ContextHelper\ContextHelper.exe" --self-test`
- macOS: `/Applications/ContextHelper.app/Contents/MacOS/ContextHelper --self-test`

It loads the settings, runs the speech detector on silence, checks the HTTPS certificates, lists the audio
devices (it records nothing), builds the window without showing it, prints `self-test ok <version>` and exits
with code 0. On an error it prints the error and exits with code 1.

## Uninstall
- Windows: **Settings → Apps → Installed apps → ContextHelper → Uninstall**. Silent:
  `"%LOCALAPPDATA%\Programs\ContextHelper\unins000.exe" /VERYSILENT /SUPPRESSMSGBOXES`.
- macOS: quit the app and move `/Applications/ContextHelper.app` to the Bin. To forget the microphone
  permission: `tccutil reset Microphone io.github.artem0513.contexthelper` (the same with `ScreenCapture` for
  the Screen Recording permission). If you do not need BlackHole any
  more, delete the Multi-Output Device in Audio MIDI Setup and remove BlackHole
  (`brew uninstall blackhole-2ch`, or the uninstaller described on the BlackHole page).
- Both: the uninstall keeps your data. Delete `~/.contexthelper` to remove the settings, the key and the
  meeting files.

## Build the installers
- Windows: `pip install -r requirements.txt -r packaging/requirements-build.txt`, install Inno Setup 6
  (`winget install --id JRSoftware.InnoSetup -e`), then run `packaging\build_windows.ps1`. Result:
  `dist\ContextHelper-Setup-<version>.exe`.
- macOS: the same `pip install`, then `bash packaging/build_macos.sh`. Result:
  `dist/ContextHelper-<version>-arm64.dmg`.

Both scripts build with PyInstaller (`packaging/ContextHelper.spec`) and run `--self-test` on the built app.
The version comes from `contexthelper/version.py`. GitHub Actions (`.github/workflows/ci.yml`) runs the tests
on every push and pull request; a `v<version>` tag builds both installers and attaches them to a GitHub
Release, and a manual run builds them as workflow artifacts without a release.
