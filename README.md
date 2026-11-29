# VHS Studio

Restore and organise digitised VHS family recordings on Windows. VHS Studio works with video files you’ve already captured. You can remove interlacing, preview restoration settings, find dates displayed by the camera, and save family notes alongside each recording. The app is available in English and German.

![VHS Studio on Windows, showing restoration settings and the recording queue](assets/screenshots/vhs-studio.png)

VHS Studio is an early release. Try it on copies of your recordings and check the results before processing your collection.

## Download

VHS Studio runs on **Windows 10 or 11 (64-bit)**. Choose the portable ZIP if you want the launcher and its documentation in one folder. Extract it and run the EXE. If you prefer a single download, run the standalone EXE directly. [Download the latest release](https://github.com/xxjonesriderxx/VHS-Studio/releases/latest).

Both versions need an internet connection on first use and run without administrator rights. Downloaded components can be reused offline. Optional features may need an additional download the first time you use them. The app checks for updates at startup and waits for active jobs to finish before applying them.

## Getting started

1. Select your digitised recordings and choose an output folder.
2. Choose the restoration steps you want. Start with deinterlacing if you see comb-like lines around movement.
3. Check the processing plan for output paths and existing-file conflicts. Try a short side-by-side preview to compare the result with the original.
4. Start processing, then play a finished video from your output folder to check it.

**Standard export leaves your source files in place.** If you enable the optional family archive mode, check the planned moves before starting. That mode can move previous versions into archive folders after verification.

## Features and settings

- **Deinterlace and upscale.** Choose QTGMC for quality or BWDIF for faster deinterlacing. QTGMC requires a compatible CPU. Optional OpenProteus upscaling doubles the resolution and requires a Vulkan-compatible graphics driver. Inspect the preview for artifacts before using it on a whole recording.
- **Choose a video format.** H.265 is the default. Choose H.264 for broader playback compatibility or AV1 for efficient compression if longer processing times are acceptable.
- **Find and review camera dates.** Choose where to look for the date stamp and set the date format used by your camera. For two-digit years, tell the app how to interpret them, for example whether `98` means `1998`. Date recognition requires Windows OCR and an installed recognition language. Double-click a result to inspect nearby frames and confirm or correct the reading. A correctly recognised date can still be wrong if the camera clock was wrong.
- **Save family notes and mark moments.** Add a title, approximate date, place or memory separately from the camera readings. Export time markers as a plain-text list for the selected recording. Notes and markers stay with that recording and leave the video itself untouched.
- **Process recordings in the background.** Choose **In the background** for lower processing priority or **Finish quickly** for normal priority. You can pause after the current video and resume the remaining recordings later. Windows notifications and automatic startup at login are optional.

Settings are saved locally. Date findings, reviews and CSV exports are stored in `_Administration/VHS-Studio` under the output folder, or under `_Verwaltung/VHS-Studio` if you already use that archive layout.

## Help and documentation

- You can create a support summary from the jobs window and preview its contents before sharing. The summary omits footage, filenames, personal paths and family notes. Reproducible bug reports and contributions are welcome.
- VHS Studio does not upload footage automatically. You can optionally use a separately configured agent to review frames or automate the app locally. [Local automation and AI review](docs/AI-CONTROL.md)
- [Development setup, tests and builds](docs/DEVELOPMENT.md)

## License and credits

VHS Studio’s own code is MIT-licensed. Third-party components retain their own licenses. **OpenProteus by SiroSky is licensed under CC BY-NC 4.0, which restricts it to noncommercial use.** [MIT license](LICENSE) · [Third-party notices](docs/THIRD-PARTY-NOTICES.md)

Thanks to FFmpeg, VapourSynth, vs-jetpack, CustomTkinter, OpenProteus and upscale-ncnn-py.
