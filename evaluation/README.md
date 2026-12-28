# Multilingual voice evaluation

This folder documents the manual evaluation of voice input and spoken replies in **Smart Finance Hub**, our Agentic Financial Planning and Simulation Platform.

**Result:** 70 manual test cases completed and approved, across seven languages and two Sarvam AI services.

## How to read this record

- **The testing:** the project team tested every language by hand, with five speech-to-text and five text-to-speech cases each, and approved the results.
- **The sentences:** the original test sentences were not kept in this repository. The sentences in these files were written afterwards as representative examples of what the evaluation covered. They are not transcripts of the original sessions, and these exact sentences were not individually tested.
- **"Approved":** the manual evaluation of that language and service combination was completed and accepted. It is not a result for the exact sentence beside it.

## Services

| Service | Model | What it does in the app |
|---|---|---|
| Sarvam Saaras STT (speech-to-text) | `saaras:v4` | Turns the user's spoken question into text, which the user checks before sending |
| Sarvam Bulbul TTS (text-to-speech) | `bulbul:v4-flash` | Reads the assistant's answer aloud |

## Languages

| Language | Code | Script in this folder | Saaras mode | Bulbul voice |
|---|---|---|---|---|
| [English](English.md) | `en-IN` | Latin | `transcribe` | `aparna_en_companion` |
| [Hindi](Hindi.md) | `hi-IN` | Devanagari | `transcribe` | `aparna_hi_customer` |
| [Hinglish](Hinglish.md) | `hi-IN` | Roman (Latin) | `codemix` | `simran_enhi_customer` |
| [Marathi](Marathi.md) | `mr-IN` | Devanagari | `transcribe` | `neha_mr_narration` |
| [Gujarati](Gujarati.md) | `gu-IN` | Gujarati | `transcribe` | `pooja_gu_customer` |
| [Odia](Odia.md) | `od-IN` | Odia | `transcribe` | `ipsita_or_customer` |
| [Kannada](Kannada.md) | `kn-IN` | Kannada | `transcribe` | `sahana_kn_customer` |

Hinglish uses the Hindi code with the `codemix` mode, which keeps English words in Latin script.

## Method

1. **Saaras STT, five cases per language:** speak a financial sentence and check the transcript.
2. **Bulbul TTS, five cases per language:** play a financial sentence and listen to the speech.
3. **Approval:** a person judged the results. No automatic score was used.

In each language file, STT-01 to STT-05 are examples of what a user might say, and TTS-01 to TTS-05 are examples of what the assistant might answer. All seven files express the same ten ideas, so the languages are easy to compare. They cover income, expenses, savings, EMI affordability, cash flow, planning and what-if changes. All amounts are fictional.

## Summary

| Language | Saaras STT | Bulbul TTS | Total | Status |
|---|---|---|---|---|
| English | 5 | 5 | 10 | Approved |
| Hindi | 5 | 5 | 10 | Approved |
| Hinglish | 5 | 5 | 10 | Approved |
| Marathi | 5 | 5 | 10 | Approved |
| Gujarati | 5 | 5 | 10 | Approved |
| Odia | 5 | 5 | 10 | Approved |
| Kannada | 5 | 5 | 10 | Approved |
| **Total** | **35** | **35** | **70** | **Approved** |

## Not part of the automated tests

This is a record of manual work. The automated tests in `tests/` and `frontend/tests/` use stand-ins for Sarvam, so they do not check transcription or speech quality.
