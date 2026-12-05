#!/bin/sh
set -eu
[ "$(uname -s)" = Darwin ] && [ "$HOME" = /Users/admin ]
ioreg -rd1 -c IOPlatformExpertDevice | grep -q VirtualMac
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
# Guest management uses Tart's guest agent over its private control socket.
if [ "${1:-}" = --disable-guest-remote-login ]; then
sudo -n launchctl disable system/com.openssh.sshd
sudo -n launchctl bootout system/com.openssh.sshd 2>/dev/null || true
sudo -n launchctl disable system/com.apple.screensharing
sudo -n launchctl bootout system/com.apple.screensharing 2>/dev/null || true
fi
brew install python@3.13 cmake git
mkdir -p "$HOME/.local/bin"
ln -sf "$(brew --prefix python@3.13)/bin/python3.13" "$HOME/.local/bin/python3"
xcodebuild -version
sudo -n mkdir -p "/Library/Application Support/agent-workbench"
sudo -n touch "/Library/Application Support/agent-workbench/tart-guest"
git config --global user.name "Workbench"
git config --global user.email workbench@localhost
sudo -n /usr/bin/safaridriver --enable
