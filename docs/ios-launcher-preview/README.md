# iOS Play launcher artwork

The native Play app uses the storm composition from `index.html`. The HTML
controls are for layout review. UIKit handles settings, file selection and
launch in the app. Open `index.html#mismatch` to preview the graphics package
error with a disabled launch button and the required package number.

## Prepare the local artwork once

Use a local CUSA01740 main menu capture at 1680 × 720 with the first item
selected, lightning on the left and no controls or HUD. The reference is
`gaia-observe-02.png` from the Hor+ title ABI run. Check the title and face
in the preview when using a different capture.

Run in this directory on the build Mac with Node and Chrome installed.
Set `CAPTURE` to the local screenshot. This exports the background, title
strip and button stroke without text controls, debug overlays or game files.

```sh
cp "${CAPTURE:?}" menu.png
tools=$(mktemp -d)
npm install --prefix "$tools" playwright-core
NODE_PATH="$tools/node_modules" node export-art.cjs
```

The export and Play build share
`~/Library/Application Support/GOW3/Launcher` across checkouts. Set
`GOW3_LAUNCHER_ART` for both commands to choose another folder. The builder
requires `Backdrop.jpg`, `Title.png` and `Stroke.png`. It copies only these
layers and adds the revision and date to `Launcher/Build.plist`. Keep the
capture, generated images and local IPA out of Git.

The alternative HTML preview at `index.html#throne` uses two additional
frames from the original opening credits. These are optional and excluded
from the app. Set `GAME` to your game folder to preview it.

```sh
ffmpeg -v error -skip_frame nokey -i "${GAME:?}/EXEC/CINEMATICS/OPENINGCREDITS.BSF" \
  -vf 'select=eq(n\,37)' -frames:v 1 throne.png \
  -vf 'select=eq(n\,41)' -frames:v 1 temples.png
```
