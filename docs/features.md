# Everything Buff does

The short version is in the [README](../README.md).

- Wireless through the USB receiver (`1b1c:3a08` / `3a09`), and wired over a USB cable (`1b1c:3a05`).
- Sticks, triggers (full 10-bit), d-pad and every face, shoulder and menu button, laid out as an Xbox 360 pad.
- Back paddles P1-P4, side buttons S1 and S2, G1-G5 and the Player button, each assignable to any
  pad button **or any keyboard key** (quick-save, map, push-to-talk...). Each can also do
  something else when **held**: tap to reload, hold to switch weapons.
- **Starter setups** for a kind of game (shooter, racing, action / Souls-like, platformer,
  keyboard and mouse), offered when you make a game profile. Plus one-click presets for
  the sticks (precise aiming, fast turning, competitive, worn stick), triggers (normal,
  short pull, hair trigger), rumble (subtle, normal, strong) and the back paddles (face
  buttons, stick clicks). Each one just fills in the settings, so you can see and change
  everything it did.
- **Per-game profiles** for any game: Steam games, and games from Heroic, Lutris or an
  emulator (start the game, then pick it under "Running now"). Buff spots the game you
  start and switches to its settings, and back when you quit.
- **Main buttons can be changed too**, with one-click layouts (Nintendo-style A/B and
  X/Y, swapped bumpers) and an option to swap the sticks.
- **Shift**: hold a chosen button (a paddle works well) for a second layout, so every
  button can do two things.
- **Sniper mode**: hold a button to slow the aiming stick down for precise shots.
- Stick dead zone, outer edge, response curve, separate left/right and up/down speed,
  and an **anti-dead zone** that skips the game's own dead zone so the slightest aim
  registers. Sliders and aim presets affect both sticks by default. Turn off **Link both sticks**
  to start with matching values and tune each independently. In the quick menu, use
  **Adjust** to choose a stick. Linking again uses the left stick settings for both.
  Trigger start and end points are adjustable too.
- **Keyboard and mouse mode** for games without controller support: the left stick
  presses W A S D, the right stick looks around with the mouse, the triggers click, and
  one click sets the buttons to common game keys.
- **Lights**: a colour and brightness for the G-key strip, or off, per game if you like.
  To save battery they can dim when idle and when the battery is low.
- **Battery** in the app's top bar, the tray and the Quick Menu Overlay: charging, full, draining
  (with time left) and charging problems, with a warning at 15% and 5%, a reminder to charge
  when a game closes on a low battery, and a note when it's fully charged.
- **Wireless signal bars** (from how quickly the controller answers, since it doesn't report
  its signal), a pop-up if it turns weak mid-game, and a tip if the connection keeps dropping.
- **Sleep timer** (Settings → Rumble, lights and sleep): choose when the controller switches itself off (1 minute to 1 hour, or
  never), instead of its fixed 10 minutes. While its headset is in use (a call, a video, music) it stays awake
  even with the controller put down, and the timer counts again once the headset has gone unused that long
  (`awake_with_sound` under `[power]`; a call counts even when nobody talks, other sound only when something plays).
- **Toggle buttons**: press once to hold, again to let go (sprint, aim...).
- **Hair triggers**, **turbo** (chosen buttons repeat while held) and three **macros**
  (a series of presses, built step by step or recorded from the controller) for any
  extra button.
- **Shortcuts:** hold the Player button and press G1 to follow the running game's
  profile, G2 / G3 for the previous / next profile, G4 for **desktop mode** (the left
  stick moves the mouse, A clicks, the d-pad is the arrow keys; also in the Quick Menu
  Overlay, the tray menu and the app). Desktop mode stays on
  through a driver restart. Settings picked by hand during a game go back to following
  the game when it closes.
- **Headset and mic** (Settings → Headset and mic): headset volume, mic level and a live mic
  test. Playback goes up to 150% in the app, Quick Menu and Buff volume shortcuts.
  Above 100% uses software gain and may distort. Mute the mic from any button (a short buzz and a notification say which), or hold
  Player and press d-pad up/down for volume and d-pad left for the mic. Tap a Buff volume
  button for 1% or hold for continuous adjustment after 0.4 seconds. Hear your own
  voice (sidetone, from the controller or, for quiet mics, through Buff); a voice changer; push to talk; use the headset and its mic as the computer's default while the
  controller is on (and switch back to your speakers when the headset is unplugged); and full headset volume (Linux's 100% otherwise reaches about half).
- **Mic sensitivity** in Settings → Headset and mic or Quick Menu → Sound adjusts the
  noise filter's speech detection. Start at 50%. Raise it if soft words get cut off or
  lower it if background sounds come through. Use Mic level for loudness. Select
  **Buff Mic** in games or chat and **Monitor through → Buff effects** in the
  Quick Menu to hear the changed voice yourself.
- **Button History Overlay** (for practising combos: choose how many rows, how long they stay, where it sits or drag it, size, see-through, timing and the right stick, with a live preview), **the light as a signal** (mic muted, push to talk, recording)
- **Quick Menu Overlay** (Settings → Overlay → Quick Menu Overlay): Automatic opens with
  one tap of **G1**. Tap again to close. Button History has no button until you choose
  one (a paddle or a G key works well). Each overlay can use a tap,
  a half-second hold (short taps reach the game), or No button. A selected shortcut
  missing on a controller falls back to G1.
  The Quick Menu includes the settings in use, volume, mic,
  starter setups, and sections for sound, sticks and triggers (presets, sliders and
  sniper speed), and buttons, rumble and light. It can also make a profile for the game
  you're in. Arrange its rows in your own order, hide the ones you don't use, and choose
  where it sits (any corner, the middle of any side, the centre, or drag it to your own
  spot), its size, highlight colour, how see-through it is and when it closes. The menu
  shows on screen while you change how it looks, so you can see the result. The d-pad moves, A opens or uses, B goes back and
  closes; the game doesn't see the controller meanwhile, and the controller's light
  turns amber. On KDE, Sway and Hyprland it's a true overlay (layer shell) on the
  monitor you're playing on.
- **News over the game**: low battery, the settings switching with a game, and the
  controller connecting show briefly at the bottom of the screen, with a small battery
  mark in the corner at 15% or less. Volume and mic changes flash a small bar.
- **Game volume and Chat volume** (Quick Menu): turn the game or the voice chat (Discord, Steam,
  TeamSpeak, Mumble and others) up or down on its own. Sound from a web browser or a music
  player is left alone, so a chat in a browser needs the desktop's volume settings.
- **A lost headset comes back**: if the sound system drops the headset's output or mic (it can when
  the headset's mode is changed while in use), Buff brings it back and says so. It never changes an
  output or mode you picked. **Fix my sound** (Quick Menu → Sound) does more: it resets the headset and
  its mic and puts the game and voice chat on them. It leaves a muted mic muted.
- **Per-game volume**: a profile can keep its own headset volume and mic level.
- **Finding your way**: settings are grouped with a search box, each setting explains
  itself in a (?) pop-up, a dot marks pages changed from the defaults (with Reset this
  page), and a welcome guide walks new users through the basics.
- **Back up and restore** (Tools): all settings, profiles, controller choices, macros and learned layouts in
  one file.
- **Restart and quit** from the app or the tray icon, for when something is stuck. Only
  one copy of each part of Buff runs; opening the app again brings its window forward.
- **Headset sound** (Settings → Equalizer and effects): a 10-band equalizer (31 Hz to 16 kHz) with
  presets (Flat, Bass boost, Footsteps, Voice and chat, Music, Movies, Treble boost) that
  changes live and is kept per game profile; **virtual surround**, which places a game's
  7.1 speakers around your head in the headphones; and **night mode**, which evens out
  loud and quiet sounds. All of it runs in PipeWire's own filter-chain. Night mode needs
  the swh LADSPA plugins (`ladspa-swh-plugins` on Fedora, `swh-plugins` on Arch).
- **Mic noise filter** (Settings → Headset and mic): takes fans, keyboards and hum off your
  voice with RNNoise, as a "Buff Mic". Needs `ladspa-noise-suppression-for-voice`
  (Fedora) or `noise-suppression-for-voice` (Arch).
- **Find my controller** (Tools): it buzzes at full strength and flashes for 10 seconds.
- **Up to four controllers**, each with its own receiver or cable: each gets its own
  virtual Xbox pad (player 1-4, in the order they switch on), rumble, sleep timer and
  battery estimate, also with two of the same model. The computer uses one headset and
  mic: the lowest-numbered player's. The light strip can show the player number. A cable plugged in while the controller's
  switch is on wireless only charges it (it shows up as 1b1c:3a06, with no gamepad), so
  it stays one player.
- **Switch controllers mid-game** from the replacement controller’s Quick Menu.
  Highlight **Player slot**, choose P1–P4 with left/right, then confirm with A.
  An occupied slot swaps the controllers. An empty slot
  moves just yours. You can also select a controller in **Test → Assign player**.
  Swapping keeps both virtual pads connected. Games that only detect pads at launch
  may ignore a newly created slot. Player numbers in Buff can differ from a game's.
- **Stick check** (of the controller picked on the Test tab) that measures drift at rest and how far each stick reaches round its
  edge, then suggests a dead zone and a full-push point.
- **Live preview**: the Test tab shows what you do and, next to it, what the game gets
  after your dead zones, curves, trigger points and sniper mode.
- **Export and import** settings, to share a game's profile.
- Hides the receiver's own scrambled gamepad from games while it runs, so games see one controller.
- **Rumble**: games' rumble reaches both motors, with a strength boost (up to 500%), a separate strength for each motor (turn down the heavy thud, keep the light buzz), and a minimum length that makes short rumbles like gunshots easier to feel.
- Copes with the controller sleeping and waking, and keeps the same virtual pad when
  the driver restarts, so games and Steam never lose the controller.

Tested on Nobara (Fedora) with Far Cry 4 and Cyberpunk 2077 under Proton, with one
controller. Buff is new: if something doesn't work for you, please
[report it](../README.md#reporting-a-problem).

## Button assignments and controller choices

- Click a button in **Test** to open its assignment in the selected Settings profile.
  **Review assignments** flags overlapping shortcuts. Extra buttons support tap, hold
  and double tap. Only a button with a double tap assigned waits 250 ms for another tap.
- Under **Tools → Settings for each controller**, choose a profile for a model or for one
  connected player. Buff uses a locally keyed identifier when the controller supplies a
  stable ID. The key and individual choices stay out of exported backups. Controllers
  without a stable ID share model preferences. Switching between the cable and the
  receiver may change the ID. During a driver session a reconnecting pad can reclaim its previous free player slot.

## Steam, Discord and in-game voice chat

With a supported SCUF headset mic, open **Settings → Sound → Headset and mic**.
Enable **Keep Buff Mic available between voice changes** and save. It keeps
the virtual mic connected when switching back to your natural voice. Leave your
chat input on **Default** to follow system mic changes, or explicitly select
**Buff Mic** to use its effects. Headset auto-switching is a separate setting.

Open the chat app's mic test and check that its input is Buff Mic.
If your voice gets cut off, check voice activation, push to talk and the app's noise
suppression in a mic test. The app controls what it sends to other people.

## No rumble? Eco mode

The controller has a battery-saving **eco mode that silences the rumble motors**, and a
hardware press of **G5 toggles it**. A controller can arrive with it switched on. Buff
checks when the controller connects and after every G5 press, and switches eco mode back
off (the "Keep eco mode off" setting). Turn that setting off if you'd rather keep eco
mode for battery life.
