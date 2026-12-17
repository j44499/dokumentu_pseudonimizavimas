# Dokumentų pseudonimizavimas

**Lietuviškai** · [English below](#english)

Programa pakeičia dokumentuose vardus, įmonių pavadinimus, adresus, kodus ir kontaktus žymėmis, pvz.
`[ASMUO k4m]`, kad dokumentą būtų galima saugiau perduoti dirbtiniam intelektui ar kitiems. Vėliau tikras
reikšmes ji atkuria. Viskas vyksta jūsų kompiuteryje: interneto ryšio nereikia.

- **Failai:** DOCX, PDF, ADOC (pasirašyti dokumentai), DOC, RTF, TXT. Skenuoti dokumentai (OCR) – kitose programos versijose.
- **Peržiūra klaviatūra:** ↓ ↑ kita žymė, ← → jos vietos, tarpas – rodyti / maskuoti, N – kita nepatikrinta,
  pažymėtas tekstas + M – paslėpti praleistą žodį.
- **Atkūrimas:** įklijuokite DI atsakymą su žymėmis arba įkelkite DOCX – tikros reikšmės grąžinamos.
- **Datos lieka matomos** (išskyrus gimimo datas): taisyklės aprašytos `maskcore/dates.py`.

Užmaskavimas niekada nėra visiškai tikslus: programa sąmoningai linkusi paslėpti daugiau, nei reikia.
Prieš perduodami dokumentą, peržiūrėkite žymes. Duomenys pseudonimizuojami, ne anonimizuojami.

Ši programa – dalis platesnio sprendimo privačiam darbui su dirbtiniu intelektu, apimančio integracijas su
įvairiais verslo procesais ir procedūromis. Klausimai laukiami: microsoft.unbeaten032@passinbox.com

Įdiegimas: Microsoft Store. Licencija: [GNU AGPL-3.0](LICENSE).

---

## English

Replaces names, company names, addresses, codes and contacts in Lithuanian documents with placeholders such as
`[ASMUO k4m]`, so a document can be passed on (to an AI, for example) more safely, and puts the real values back
later. Everything runs on your computer; no internet connection is needed.

- **Files:** DOCX, PDF, ADOC (Lithuanian signed documents), DOC, RTF, TXT. Scanned documents (OCR) are in other versions of the program.
- **Keyboard review** of every mask; missed words can be hidden by hand.
- **Restore:** paste an AI's answer with placeholders, or a DOCX, and the real values come back.
- **Dates stay visible** (except birth dates): the rules are in `maskcore/dates.py`.

Masking is never perfect and leans towards hiding too much: review the masks before you pass a document on. The
data is pseudonymised, not anonymised.

This program is part of a wider solution for private work with AI, involving integrations with various
business processes, flows and procedures. Any inquiries are welcome: microsoft.unbeaten032@passinbox.com

### Code

- `maskcore/` – reading documents and masking, each step in an isolated worker with no network ("boxes",
  see `maskcore/README.md`).
- `maskapp/` – the program's window (pywebview).
- `tests/` – `pip install -e ".[app,dev]"`, then `pytest`. The masking model is published with each release.

Contributions are welcome under the terms in [CONTRIBUTING.md](CONTRIBUTING.md). Licence: [GNU AGPL-3.0](LICENSE).
Third-party components: [NOTICE](NOTICE). Privacy: [PRIVACY.md](PRIVACY.md).
