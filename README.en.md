# notdizin

[Türkçe](README.md)

Makes a folder of PDF and Markdown lecture notes searchable on your own computer. It

- converts PDFs to **clean Markdown**: headings, lists, tables, two-column and scanned pages,
- **tags** every document with its topics,
- **searches** the notes and shows the file, the page or line, and the section of every hit,
- **summarises** a file or a topic and collects the sentences that fit a question. Every sentence is
  taken verbatim from your notes and shown with its source.

Once installed, it needs no internet connection, account or language model. The interface is in Turkish;
the notes can be in Turkish or English.

![Search results with page numbers on the left and topics on the right](docs/arama.png)

## Install

It runs on Windows, macOS and Linux. Install
[uv](https://docs.astral.sh/uv/getting-started/installation/) first, then:

```bash
uv tool install https://github.com/Furkanhq/notdizin/archive/main.zip
```

`uv tool upgrade notdizin` moves to a newer version. `pipx install` with the same address works too and
needs Python 3.10 or newer.

## Use

```bash
notdizin index ~/Lectures             # later runs only read new and changed files
notdizin search chain rule
notdizin summarize integral.pdf
notdizin summarize "how is a deadlock prevented?"
notdizin web                          # search and summarise in the browser, only on this computer
```

`topics`, `docs` and `status` list the topics, the documents and the files that could not be read.
`notdizin COMMAND --help` shows the options, for example `--ders` (course: the first folder level),
`--konu` (topic) and `--json`.

Your files are never changed. The clean Markdown, a topic index (`KONULAR.md`) and the search index
(SQLite FTS5) go to `_notdizin` inside the folder, and the path of the last scanned folder to
`~/.notdizin.json`.

Scanned pages are read with the text recognition of macOS, which also reads handwriting, though with
many mistakes. On Windows and Linux install
[tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html) with the language data of your
notes (`tur` for Turkish).

## Limits

- It does not know synonyms and does not translate: a Turkish query does not find an English note.
- Topics are chosen by statistics. They are good for notes with proper headings and weaker for
  papers, exams, worksheets, language books and scanned handwriting.
- Complicated tables and formulas in PDFs can come out broken.

[README.md](README.md) (Turkish) has the details and the measurements. License: [MIT](LICENSE)
