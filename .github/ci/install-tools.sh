#!/bin/sh
# CI 用：把引擎要求的 chezmoi 與 Gitleaks 裝到 ~/.local/bin（或 TOOLS_PREFIX），並確認 git、python3 符合需求。
# 不用 sudo；兩個安裝都下載官方 release 的封存檔並核對寫死的 SHA-256，不執行任何下載來的安裝腳本。
set -eu
CHEZMOI_VERSION=2.71.1
repo=$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd -P)
bindir=${TOOLS_PREFIX:-$HOME/.local/bin}
mkdir -p "$bindir"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
fail() { echo "FAIL $1"; exit 1; }

# chezmoi：SHA-256 取自官方的 chezmoi_2.71.1_checksums.txt，與 install-windows-tools.ps1 同一個版本
case "$(uname -s)/$(uname -m)" in
  Darwin/arm64)  asset=darwin_arm64; sum=9fad1201c328428634b8a086f767df0dfe6dd3ea1128a2a7c45bc0b16641e294 ;;
  Darwin/x86_64) asset=darwin_amd64; sum=1551f07cab00441540a12e663ffbf4645664319c0f91d30a5f9a255470b561cc ;;
  Linux/x86_64)  asset=linux_amd64;  sum=e1fb16c962644d57f4d451c324aa86163d00faf5d035500f41fb48943a66dfed ;;
  Linux/aarch64|Linux/arm64) asset=linux_arm64; sum=6e88c8150d3d54533ba2f335a52c2ac7b67259c525ba0f19091fc078b6852154 ;;
  *) fail "unsupported platform $(uname -s)/$(uname -m)" ;;
esac
if command -v shasum >/dev/null; then digest() { shasum -a 256 "$1" | cut -d' ' -f1; }
elif command -v sha256sum >/dev/null; then digest() { sha256sum "$1" | cut -d' ' -f1; }
else fail 'shasum or sha256sum required'; fi
url="https://github.com/twpayne/chezmoi/releases/download/v$CHEZMOI_VERSION/chezmoi_${CHEZMOI_VERSION}_$asset.tar.gz"
curl -fsSL --proto '=https' --max-time 120 -o "$tmp/chezmoi.tgz" "$url" || fail "download failed: $url"
actual=$(digest "$tmp/chezmoi.tgz")
[ "$actual" = "$sum" ] || fail "chezmoi checksum mismatch for $asset: expected $sum got $actual"
tar -xzf "$tmp/chezmoi.tgz" -C "$tmp" chezmoi || fail 'archive does not contain the chezmoi binary'
chmod 755 "$tmp/chezmoi"
mv -f "$tmp/chezmoi" "$bindir/chezmoi"
echo "INSTALLED chezmoi $CHEZMOI_VERSION at $bindir/chezmoi (sha256 verified)"

GITLEAKS_PREFIX=$bindir sh "$repo/setup/install-gitleaks.sh"

PATH="$bindir:$PATH"
git --no-lazy-fetch --version >/dev/null 2>&1 || { echo "FAIL git $(git --version) lacks --no-lazy-fetch (need 2.45+)"; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "FAIL python3 older than 3.9"; exit 1; }
echo "git:      $(command -v git) $(git --version)"
echo "python3:  $(command -v python3) $(python3 --version)"
echo "chezmoi:  $(chezmoi --version)"
echo "gitleaks: $(gitleaks version)"
