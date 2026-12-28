<h1 align="center">
  <img src="assets/icon.png" width="46" height="46" align="center" alt="">
  女娲 · Nuwa
</h1>

<p align="center"><strong>Turn PDFs and photos into editable Word files. Check each page against the original.</strong></p>
<p align="center">Offline OCR in five languages · No account required · Apache 2.0</p>
<p align="center"><a href="../README.md">简体中文</a> · <b>English</b> · <a href="ja.md">日本語</a> · <a href="ru.md">Русский</a> · <a href="ko.md">한국어</a></p>

<h3 align="center">
  <a href="../../../releases/download/v1.1.0-beta/Nuwa-Setup-x64.exe">⬇ Download for Windows · x64</a>
</h3>
<p align="center">
  v1.1.0 beta · Unsigned installer · <a href="../../../releases/tag/v1.1.0-beta">Release notes and SHA-256</a>
</p>

![Original, Word preview and editable unit price](assets/compare-en.png)

**New in v1.1.0 beta**  In High fidelity mode, Nuwa groups suitable column text into paragraphs and restores regular numeric rows as editable cells. Captions and complex headers may stay positioned. Larger edits can add pages.

**A table you can edit**　The first table in our [synthetic example](../examples/sample.py) starts as an image. Nuwa turns it into Word cells. Select the price `8000` to check it against the original. If you change it to `8100`, remember to update the total for three units to `24300`.

## Install the Windows app

1. Download [`Nuwa-Setup-x64.exe`](../../../releases/download/v1.1.0-beta/Nuwa-Setup-x64.exe). This is the only file you need.
2. On Windows 10 or 11 x64 with .NET Framework 4.8 or later, allow 1 GB of free space. See the release notes for signing details. Check the source and the SHA-256 in the release notes before opening it.
3. Run the installer, choose whether to create a desktop shortcut and click **Install**. Nuwa installs for the current account and includes offline OCR for all five languages. No command line or separate Python installation is needed.

Conversion runs locally without Microsoft Office. This CPU build disables ONNX Runtime telemetry before loading the models. Uninstall the first beta before upgrading. Your documents and local review records are retained.

Close Nuwa before running the installer again to update or repair. Uninstall **女娲 (Nuwa)** under Windows Settings → Apps. Your documents and local review history are retained.

![女娲 · en](assets/home-en.png)

## Convert your first file

1. Open **女娲** from the Start menu or desktop. Choose **English** from the globe menu at the top right.
2. Drag in PDFs, JPGs or PNGs, or press **Ctrl + O**. In **Settings**, leave the page box empty for the whole PDF, or enter `1,3-5`.
3. Choose **Local conversion**, check **Save to**, then select **Convert**. Each input creates one DOCX. Existing names get a numeric suffix.
4. Double-click a finished item. Select a paragraph or cell on the right, compare it with the source, then press **Ctrl + S** to save an edited copy.

| Task | Start with |
| --- | --- |
| Routine batches | Local conversion |
| Scans or photographs | Detect scans automatically. Check decimal points and edges. |
| Forms with strict page breaks | Word · Full. The desktop Word app is required. No add-in is needed. |
| No Microsoft Word | Local conversion or LibreOffice |
| Unsure which editor is available | Auto · Prefer Word tries Word, LibreOffice and local conversion in order. |

**Resume editing** opens a DOCX saved on this computer. Keep both files in place. Moving or editing them outside the app can invalidate the saved position. The checklist refers to the first draft.

Interface language does not translate documents or change OCR models. In **Settings → OCR language**, choose Chinese and English, Japanese, Russian or Korean. Auto-detect selects a model for each scan region. Set a language manually for short or mixed text. For source builds, see the [OCR model guide](../THIRD_PARTY.md). Check vertical text, spacing and column order. Some diagnostics remain in the engine or system language. Check equations, complex tables, handwritten text and amounts manually. A visible signature is an image in Word. Validate the digital signature in the original PDF.

[Build, CLI and Python API](development.md) · [License](../LICENSE) · [Third-party components](../THIRD_PARTY.md) · [Maintainer preferences](../CLAUDE.md)

[Code signing policy](code-signing.md) · [Privacy policy](privacy.md)
