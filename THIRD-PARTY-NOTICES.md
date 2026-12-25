# Third-party materials

## Inside this repository and `ToText-Windows.zip`

| What | License | Source |
|---|---|---|
| Fonts IBM Plex Sans and IBM Plex Mono, Copyright © 2017 IBM Corp. | SIL Open Font License 1.1, text in [vtekst/assets/fonts/LICENSE-IBM-Plex.txt](vtekst/assets/fonts/LICENSE-IBM-Plex.txt) | https://github.com/IBM/plex |
| Icons Lucide, Copyright © 2022 Lucide Contributors, partly Cole Bemis (Feather) | ISC, partly MIT, text in [vtekst/assets/icons/LICENSE-lucide.txt](vtekst/assets/icons/LICENSE-lucide.txt) | https://github.com/lucide-icons/lucide |

Nothing else is included. `ToText.exe` is built from the folder `launcher` and contains no foreign code.

## Downloaded at the first start

`ToText.exe` downloads these from their official places to the PC of the user. They are not part of this repository or of the zip. The exact versions are in `uv.lock`.

| What | License | Source |
|---|---|---|
| uv, the installer of Python and the libraries | MIT or Apache 2.0 | https://github.com/astral-sh/uv |
| Python 3.14, built by Astral | PSF License Version 2; its parts have [licenses of their own](https://docs.python.org/3.14/license.html) | https://github.com/astral-sh/python-build-standalone |
| PySide6 and Qt 6 (Essentials and Addons), shiboken6 | LGPL 3.0 (one of the licenses to choose from) | https://code.qt.io/cgit/pyside/pyside-setup.git |
| FFmpeg inside Qt | LGPL 2.1 or later | https://ffmpeg.org |
| faster-whisper | MIT | https://github.com/SYSTRAN/faster-whisper |
| CTranslate2 | MIT | https://github.com/OpenNMT/CTranslate2 |
| ONNX Runtime | MIT | https://github.com/microsoft/onnxruntime |
| sherpa-onnx | Apache 2.0 | https://github.com/k2-fsa/sherpa-onnx |
| PyAV | BSD 3-Clause | https://github.com/PyAV-Org/PyAV |
| FFmpeg inside PyAV | LGPL 3.0 or later | https://ffmpeg.org |
| x264 and x265, which come with PyAV | GPL 2.0 or later | https://www.videolan.org/developers/x264.html, https://bitbucket.org/multicoreware/x265_git |
| yt-dlp | Unlicense | https://github.com/yt-dlp/yt-dlp |
| yt-dlp-ejs | Unlicense, MIT and ISC | https://github.com/yt-dlp/ejs |
| mutagen (used by yt-dlp) | GPL 2.0 or later | https://github.com/quodlibet/mutagen |
| Deno | MIT | https://github.com/denoland/deno |
| pypdfium2 with PDFium | BSD 3-Clause, Apache 2.0 and licenses of the parts of PDFium | https://github.com/pypdfium2-team/pypdfium2 |
| python-docx | MIT | https://github.com/python-openxml/python-docx |
| python-pptx | MIT | https://github.com/scanny/python-pptx |
| openpyxl, et_xmlfile | MIT | https://foss.heptapod.net/openpyxl/openpyxl |
| striprtf | BSD 3-Clause | https://github.com/joshy/striprtf |
| charset-normalizer | MIT | https://github.com/jawah/charset_normalizer |
| NumPy | BSD 3-Clause and licenses of its parts | https://github.com/numpy/numpy |
| Hugging Face Hub, Tokenizers, hf-xet | Apache 2.0 | https://github.com/huggingface |
| NVIDIA cuBLAS, cuDNN and nvrtc, only with the choice "NVIDIA graphics card" | NVIDIA's own license, see the pages of [cuBLAS](https://pypi.org/project/nvidia-cublas-cu12/) and [cuDNN](https://pypi.org/project/nvidia-cudnn-cu12/) | https://developer.nvidia.com |

Smaller libraries which the ones above need:

- MIT: anyio, Brotli, filelock, h11, PyYAML, truststore, urllib3
- BSD: click, colorama, fsspec, httpcore2, httpx2, idna, lxml, protobuf, pycryptodomex, websockets, XlsxWriter
- Apache 2.0: flatbuffers, requests; Apache 2.0 or BSD: packaging
- MPL 2.0: certifi, tqdm (also MIT)
- MIT-CMU: Pillow
- PSF License Version 2: typing_extensions

## Models, downloaded when they are needed

| What | License | Source |
|---|---|---|
| Whisper large-v3-turbo by OpenAI ("Fast"), converted for faster-whisper | MIT | https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo |
| Whisper large-v3 by OpenAI ("Accurate"), converted for faster-whisper | Apache 2.0 for the model, MIT for the conversion | https://huggingface.co/Systran/faster-whisper-large-v3 |
| pyannote segmentation 3.0, finds who speaks when | MIT, Copyright © CNRS | https://huggingface.co/pyannote/segmentation-3.0 |
| TitaNet large by NVIDIA, tells voices apart | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | https://huggingface.co/nvidia/speakerverification_en_titanet_large |
| NLLB-200 1.3B and 3.3B by Meta, translation, converted for CTranslate2 | [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/): **not for commercial use** | https://huggingface.co/OpenNMT/nllb-200-distilled-1.3B-ct2-int8, https://huggingface.co/OpenNMT/nllb-200-3.3B-ct2-int8 |

The two speaker models come as files for ONNX from the [releases of sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx/releases).

NVIDIA, GeForce, YouTube, Whisper and other names belong to their owners. ToText is not affiliated with or endorsed by any of them.
