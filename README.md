# ToText

English | [Русский](README.ru.md)

A Windows program that turns recordings, videos, links (YouTube and other sites) and documents into text. Speech is recognized **on your own PC**: no account, no server, your files are not uploaded anywhere. The text is split by speakers, and you can correct it, translate it and save it as .txt or as subtitles.

## Download

**[Download ToText-Windows.zip](https://github.com/loollolka/ToText/releases/latest/download/ToText-Windows.zip)** (0.6 MB, Windows 10 or 11, 64-bit)

The archive is small because the rest is downloaded once at the first start: 340 MB if the processor does the work, 1.7 GB for an NVIDIA graphics card. With the first recording comes a speech model, 1.6 GB (Fast) or 3.1 GB (Accurate).

1. Unpack the whole archive into a folder where it will stay: right-click it, then "Extract All".
2. Run `ToText.exe`. The file has no paid signature, so Windows may show "Windows protected your PC": click "More info", then "Run anyway". The SHA-256 of the archive is in the release notes, and you can build the program yourself, see below.
3. Choose "NVIDIA graphics card" or "Processor only" and press "Download and start". You do not need Python, git or administrator rights. The program opens by itself when it is ready.
4. Drop a file into the window or paste a link with Ctrl+V, then press "Convert".
5. To update, close the program, delete its folder and unpack the new one in the same place. Settings, libraries and models stay.
6. To remove it, open the "⋯" menu and untick "Convert to txt" if you turned it on, close the program, then delete its folder and the folder `%LOCALAPPDATA%\VTekst`.

The program starts in English. To switch to Russian, press RU at the top of the window.

## Screenshots

| | |
|---|---|
| **The text, split by speakers**<br>[![Text](docs/text-en.jpg)](docs/text-en.jpg) | **Translation**<br>[![Translation](docs/translation-en.jpg)](docs/translation-en.jpg) |
| **Only a part of a recording**<br>[![Part](docs/part-en.jpg)](docs/part-en.jpg) | **Documents; the window follows the light or dark theme of Windows**<br>[![Document](docs/document-en.jpg)](docs/document-en.jpg) |
| **Empty window**<br>[![Start](docs/start-en.jpg)](docs/start-en.jpg) | **The first start**<br>[![First start](docs/setup-en.jpg)](docs/setup-en.jpg) |

The recordings, names and texts in the pictures are made up.

## What is inside

- **Recordings and videos**: mp3, wav, m4a, ogg, flac, mp4, mkv, avi, mov, webm and others. Several files wait in a queue.
- **Links**: YouTube and other sites. Only the sound is downloaded, and it is deleted after 3 days.
- **Documents**: PDF, Word, PowerPoint, Excel, ODT, RTF, HTML, FB2, EPUB and plain text files.
- **Languages of the speech**: English, Ukrainian, Russian, Polish, German, French, Spanish, or found automatically.
- **Speakers**: two or more, found automatically or by a number you set. You can rename them and move a line to another speaker.
- **A part of a recording**, for example from 5:30 to 12:00.
- **Player**: click a line to hear it. Double-click it to correct the text, Ctrl+Z takes a correction back, Ctrl+F searches.
- **Translation** into English, Ukrainian and Russian, also on your PC.
- **Saving**: .txt with or without timestamps, .srt subtitles, or a .txt next to every file by itself.
- **"Convert to txt" in the right-click menu of files**, if you want it. It is off until you turn it on, at the first start or in the "⋯" menu.

## Requirements

- **Windows 10 (version 1809 or later) or 11, 64-bit.** PCs with an ARM processor are not supported. If Smart App Control is on in Windows 11, it may block the program, because it has no paid signature, and then there is no "Run anyway".
- **Free space on the disk**: about 3 GB for the processor and Fast, about 5 GB for an NVIDIA card and Fast, about 13 GB with every model.
- **Memory**: with Fast on the processor the program needed 2 GB. Accurate needs more, this was not measured.
- **Internet** for the first start, for the models and for links. After that, files are converted without it.
- **An NVIDIA graphics card is not required**, but with one the work goes several times faster. It has to be a GeForce GTX 16, RTX 20 or newer with 3 GB of memory or more and the driver 528.33 or newer (570.65 for RTX 50). If too little of its memory is free, the program uses the processor by itself.
- **AMD and Intel graphics** are not used: there the processor does the work.

## Good to know

- **Speed**: a recording of 5 minutes with quality Fast and two speakers took 11 seconds on a GeForce RTX 4060 Ti and about a minute on a Ryzen 5 7500F processor. Older PCs need more time.
- **Mistakes**: speech recognition is wrong now and then, above all with names, noise and people talking at the same time. Read the text before you rely on it.
- **What goes online**: the program downloads from github.com, pypi.org and huggingface.co, and from the site of a link you add. It sends no recordings, texts or statistics.
- **A link does not work any more**: sites change, and the downloader has to follow. Open "⋯" → "Update the video downloader". Download only what you are allowed to.
- **Translation is not for commercial use**: this is what the license of its models (NLLB-200 by Meta, CC BY-NC 4.0) says.
- **Scans and photos** contain no text, so nothing can be taken out of them. If only some pages of a PDF are scans, the program says how many.
- **Windows 11** shows "Convert to txt" under "Show more options".
- **If the program does not start**, `ToText.exe` says why and offers to install the libraries again. The same window is in "⋯" → "Repair or change the libraries…".
- **Where things are**: `%LOCALAPPDATA%\VTekst` holds the libraries (`venv`, `python`), the models, the sound from links (`downloads`), the settings and the logs. The folder of the program holds only the program and can be moved.

## Building

Double-click `build.cmd`. There is nothing to install: it uses the C# compiler that is a part of Windows. `ToText.exe` appears next to the code and `ToText-Windows.zip` in the folder `dist`.

- Tests, with [uv](https://docs.astral.sh/uv/): `uv run pytest`
- Every visible text is written in place as a pair, `T("русский", "English")`, see `vtekst/i18n.py` and `launcher/Loc.cs`.
- The pictures are made by the program itself with made-up texts: `uv run run.pyw --shots <folder> --lang=en`, and `ToText.exe --shots <folder> --lang=en` for the window of the first start.
- For tests, the environment variable `TOTEXT_DATA` sets another data folder.

Fonts, icons, libraries and models have their own licenses, see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). ToText is not affiliated with NVIDIA, OpenAI, Meta or YouTube.
