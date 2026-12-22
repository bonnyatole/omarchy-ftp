#!/usr/bin/env bash
# Developer helper: copy this working tree into your Omarchy user plugin folder
# (~/.config/omarchy/plugins/<id>) so you can test local changes.
#
# Users do NOT need this script. To install the published plugin use:
#     omarchy plugin add https://github.com/bonnyatole/omarchy-ftp.git --enable
#
# It copies (not symlinks: plugin folders must not contain symlinks), validates the
# copy with `omarchy plugin validate` BEFORE touching an existing install, and never
# runs any plugin code.
set -euo pipefail

src="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
files=(manifest.json Panel.qml FilePane.qml LoginForm.qml FtpField.qml FtpButton.qml
       FtpText.qml ConfirmDialog.qml PromptDialog.qml Model.js ftp_helper.py)
optional=(LICENSE README.md preview.png)

id="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$src/manifest.json")"

# Validate the id BEFORE it is used to build a path that gets deleted.
if ! [[ "$id" =~ ^[a-z0-9]([a-z0-9_-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9_-]*[a-z0-9])?)+$ ]] || [ "${#id}" -gt 100 ]; then
    echo "Refusing to install: manifest id '$id' is not a valid dotted plugin id (e.g. io.github.you.name)." >&2
    exit 1
fi
# Reserved namespaces: omarchy.* belongs to the built-in plugins (omacom.* was their old name).
case "$id" in
    omarchy|omarchy.*|omacom|omacom.*)
        echo "Refusing to install: the id '$id' is in a namespace reserved for Omarchy's own plugins." >&2
        exit 1 ;;
esac

plugins="$(realpath -m "${XDG_CONFIG_HOME:-$HOME/.config}/omarchy/plugins")"
dest="$(realpath -m "$plugins/$id")"
if [ "$(dirname "$dest")" != "$plugins" ] || [ "$dest" = "$plugins" ]; then
    echo "Refusing to install: '$dest' is not directly inside '$plugins'." >&2
    exit 1
fi
if [ -L "$plugins/$id" ]; then
    echo "Refusing to install: '$plugins/$id' is a symlink." >&2
    exit 1
fi
if [ -e "$dest/.git" ]; then
    echo "Refusing to overwrite '$dest': it is a git checkout managed by 'omarchy plugin update'." >&2
    echo "Remove it first ('omarchy plugin remove $id') if you want to use this script." >&2
    exit 1
fi

# Stage the copy, so a bad tree never replaces a working install.
stage="$(mktemp -d)"
fresh=""
trap 'rm -rf -- "$stage"' EXIT
for f in "${files[@]}"; do
    if [ -L "$src/$f" ] || [ ! -f "$src/$f" ]; then
        echo "Refusing to install: '$f' is missing or is a symlink." >&2
        exit 1
    fi
    cp -- "$src/$f" "$stage/"
done
for f in "${optional[@]}"; do
    if [ -L "$src/$f" ]; then
        echo "Refusing to install: '$f' is a symlink." >&2
        exit 1
    fi
    if [ -f "$src/$f" ]; then cp -- "$src/$f" "$stage/"; fi
done

if command -v omarchy >/dev/null 2>&1; then
    if ! omarchy plugin validate "$stage"; then
        echo "Validation failed; nothing was installed." >&2
        exit 1
    fi
else
    echo "'omarchy' command not found: skipped validation."
fi

# Swap the new copy in. It is prepared next to the plugins folder (same filesystem), the
# old copy is renamed aside first and put back if anything fails, so an error never
# leaves you without a working install.
mkdir -p -- "$plugins"
parent="$(dirname "$plugins")"
fresh="$(mktemp -d "$parent/.plugin-install.XXXXXX")"
old=""
cleanup() { rm -rf -- "$stage" "$fresh" ${old:+"$old"}; }
trap cleanup EXIT
cp -- "$stage"/* "$fresh"/
chmod 755 -- "$fresh"
if [ -e "$dest" ]; then
    old="$parent/.plugin-old.$$.$RANDOM"
    mv -T -- "$dest" "$old"
fi
if ! mv -T -- "$fresh" "$dest"; then
    if [ -n "$old" ]; then mv -T -- "$old" "$dest" && old=""; fi
    echo "Installation failed; the previous version was left in place." >&2
    exit 1
fi

echo "Installed to: $dest"
echo "Next:  omarchy-shell shell rescanPlugins && omarchy plugin enable $id"
echo "Open:  omarchy-shell shell toggle $id      (or bind it to a key, see README)"
