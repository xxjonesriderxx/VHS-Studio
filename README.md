# VHS Studio

A Windows app for restoring and organising VHS recordings you’ve already digitised.

[Download VHS Studio for Windows 10 and 11 (64-bit)](https://github.com/xxjonesriderxx/VHS-Studio/releases/latest)

![VHS Studio showing the restoration settings, automatic upscaling and processing queue](assets/screenshots/vhs-studio.png)

## What you can do

- **Restore the picture.** Reduce comb-like lines around movement and compare a short preview with the original.
- **Check camera dates.** Find visible date stamps and review the frames around each reading.
- **Save family memories.** Add notes to a recording and export time markers as a text list.
- **Work through a collection.** Run a batch in the background or pause between recordings. During an autostart run, open VHS Studio from its icon in the Windows notification area, under the arrow beside the clock if hidden.

## Quick start

Run the standalone **EXE**, or extract the **portable ZIP** and open `VHS Studio.exe`. The first launch needs internet to set up the tools. Once downloaded, they can be used offline.

1. Put a copy of one recording in its own folder and select that folder. Choose **Export to an output folder** and pick a separate destination.
2. Try **Deinterlacing** if you see comb-like lines. Select **Check files**, then **Processing plan** to see where the result will go. For a preview, use **Try a short excerpt → Create comparison**.
3. Select **Start restoration**, then **Open output** when the finished video is ready.

To double the width and height, turn on **Upscaling (2×)**. **Auto** samples each recording and chooses one model for the whole video. You can also choose **Real-ESRGAN** or **OpenProteus** yourself. Upscaling requires a Vulkan GPU and downloads models on first use. The preview compares a short excerpt, so Auto may choose a different model for the full recording.

Standard export keeps the source in place. **Update family archive** can move source recordings and earlier versions after verifying the new output. Camera-date findings and notes are stored separately from the video in `_Administration/VHS-Studio` under the destination folder.

## Help and documentation

In **Settings → Language**, choose English, Deutsch, Español or 简体中文 (Simplified Chinese). To run a saved job at sign-in, choose **Settings → Set up auto-start → Enable auto-start**.

Open **How it works** for guidance in the app. In **Settings**, choose **Check for updates** to check for a new release. For help with a job, open **Jobs → Support summary…** to review troubleshooting information before sharing it.

[Local automation and AI review](docs/AI-CONTROL.md) · [Development and builds](docs/DEVELOPMENT.md)

## License

VHS Studio’s code uses the [MIT license](LICENSE). **Auto** can use OpenProteus, which is licensed for noncommercial use under **CC BY-NC 4.0**. Select **Real-ESRGAN** directly to use that model for the entire job. [Third-party notices](docs/THIRD-PARTY-NOTICES.md)
