Name:           buff
Version:        0.14.1
Release:        1%{?dist}
Summary:        Linux driver and app for SCUF Envision Pro controllers
License:        MIT
URL:            https://github.com/BreakingBald101/Buff
Source0:        %{url}/archive/refs/tags/v%{version}.tar.gz
BuildArch:      noarch
BuildRequires:  systemd-rpm-macros
Requires:       python3 >= 3.10
Requires:       systemd
Recommends:     python3-pyside6
Recommends:     pulseaudio-utils
Recommends:     alsa-utils
Recommends:     pipewire-utils
Recommends:     libnotify
Suggests:       ladspa-swh-plugins
Suggests:       ladspa-noise-suppression-for-voice
Suggests:       layer-shell-qt

%description
Makes the SCUF Envision Pro V2 work properly on Linux: games see a standard
Xbox pad with the right layout, rumble works, and the back paddles, side
buttons and G-keys can be set to any button, key or macro, per game.
Includes a settings app, a tray icon and in-game overlays.

%prep
%autosetup -n Buff-%{version}

%build

%install
sh packaging/files/install-files.sh . %{buildroot}
rm -f %{buildroot}/usr/share/licenses/buff/LICENSE  # %%license puts it there
# Buff's driver starts by itself at every login, for every user
mkdir -p %{buildroot}%{_userpresetdir}
echo "enable buff.service" > %{buildroot}%{_userpresetdir}/80-buff.preset

%post
%systemd_user_post buff.service
udevadm control --reload || :
if [ "$1" -eq 1 ]; then
    # Access to the controller and the virtual pad now. Not the input devices: the hide
    # rule would take the controller's own gamepad from games before Buff's driver runs.
    udevadm trigger --subsystem-match=hidraw --subsystem-match=misc || :
    echo "Buff's driver starts by itself at your next login. To start it now, as your"
    echo "normal user:  systemctl --user start buff"
else
    udevadm trigger --subsystem-match=hidraw --subsystem-match=misc --subsystem-match=input || :
    echo "Restart Buff's driver to use the new version:  systemctl --user restart buff"
fi

%preun
%systemd_user_preun buff.service

%postun
if [ "$1" -eq 0 ]; then
    udevadm control --reload || :
    # Give the controller's own gamepad back to games now, not at its next reconnect.
    udevadm trigger --subsystem-match=input --subsystem-match=hidraw || :
fi

%files
%license LICENSE
%doc README.md
/usr/share/buff
%{_bindir}/buff
%{_bindir}/buff-tray
%{_userunitdir}/buff.service
%{_userpresetdir}/80-buff.preset
%{_udevrulesdir}/70-buff.rules
%{_udevrulesdir}/71-buff-hide.rules
%{_datadir}/applications/buff.desktop
%{_datadir}/icons/hicolor/scalable/apps/buff.svg
%config(noreplace) %{_sysconfdir}/xdg/autostart/buff-tray.desktop

%changelog
* Tue Dec 22 2026 Buff contributors - 0.14.1-1
- See https://github.com/BreakingBald101/Buff/releases/tag/v0.14.1

* Sun Dec 20 2026 Buff contributors - 0.14.0-1
- See https://github.com/BreakingBald101/Buff/releases/tag/v0.14.0

* Mon Dec 14 2026 Buff contributors - 0.13.8-1
- See https://github.com/BreakingBald101/Buff/releases/tag/v0.13.8

* Sun Dec 13 2026 Buff contributors - 0.13.7-1
- See https://github.com/BreakingBald101/Buff/releases/tag/v0.13.7

* Sun Dec 13 2026 Buff contributors - 0.13.6-1
- Holds up when things go wrong: a bug in one part no longer stops the driver,
  damaged settings files fall back to defaults, and nothing stays held down when
  the controller is unplugged. The light comes back after sleep; push to talk
  and mute work in every language; sound moves on older pactl; the Quick Menu
  gives the game its input back if the overlay stops, and the tray restarts it.
  With no headset in the controller, the sound no longer jumps on connecting.
  New: a Wired / Wireless badge and a Switch off button in the app.

* Sun Dec 13 2026 Buff contributors - 0.13.5-1
- Fixes from a full audit: the headset mic is never unmuted when the controller
  connects; automatic updates work again; the driver starts by itself at login
  from the package, and removing it gives the controller back at once; the
  installer keeps a version you go back to; notifications and audio clean-up no
  longer freeze the controller; the Quick Menu Overlay shows on GNOME; Check eco
  mode keeps Buff's light; settings and profiles are saved in one step; missing
  sound commands are named.

* Sun Dec 13 2026 Buff contributors - 0.13.4-1
- Sound switches back to your speakers when the headset is unplugged from the
  controller, and to the headset when it's plugged in; battery icon (charging, full,
  draining, problems) and wireless signal bars in the app, tray and Quick Menu
  Overlay, with charge reminders and weak-signal and dropout warnings; desktop mode
  from the Quick Menu Overlay, tray and app; overlays open on the game's monitor.

* Sun Dec 13 2026 Buff contributors - 0.13.3-1
- The paddles, side buttons and G-keys keep working while Buff sets the light (G1
  closes the quick menu, G5 works with it open); G2-G4 given another job no longer
  change the volume, with the controller's rainbow copied; settings picked during
  a game go back when it closes; Button History Overlay settings; fixes from a
  stress test (broken settings files, an overlay crash).

* Sun Dec 13 2026 Buff contributors - 0.13.2-1
- Fix a driver crash whenever Buff set the lights (the quick menu vanished);
  Save in Settings no longer resets the button history button; the light signals
  use the whole light; the Quick Menu Overlay gets its own Settings page with
  regrouped pages, your own layout, placement anywhere and look options with a
  live preview; the app
  refreshes itself after updates; find my controller buzzes longer.

* Sun Dec 13 2026 Buff contributors - 0.13.1-1
- Voice changer, soundboard, push to talk, mic check; button history overlay;
  lights that pulse with rumble, show the battery or act as signals; battery time
  left; record a macro from the controller; Restart in the quick menu; installer
  fixes for new users.

* Sun Dec 13 2026 Buff contributors - 0.13.0-1
- Headset and mic page, mic boost, sidetone, equalizer, virtual surround, night mode,
  mic noise filter; quick menu overlay with sections; news over the game; per-game
  volume; find my controller; settings search, pop-up help, changed markers; backup
  and restore; welcome guide; restart/quit buttons; one copy of each part runs
* Sun Dec 13 2026 Buff contributors - 0.12.0-1
- Starter setups and presets, tap and hold, anti-dead zone, keyboard and mouse mode,
  per-axis speed, motor strengths, adjustable sleep timer; switching wired/wireless
  keeps one pad

* Sat Dec 12 2026 Buff contributors - 0.11.1-1
- Keep the controller's own gamepad away from Steam and games (stuck sticks after waking)

* Sat Dec 12 2026 Buff contributors - 0.11.0-1
- Profiles for any game, shift layout, sniper mode, live preview, auto-update
* Sat Dec 12 2026 Buff contributors - 0.10.0-1
- Appearance options, a reorganised app, Buff's own icon, security policy

* Sat Dec 12 2026 Buff contributors - 0.9.0-1
- First package
