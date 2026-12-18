# Privacy in DroidNote

[Português](PRIVACY.pt-BR.md) · Version 2.8 · Updated on December 18, 2026

DroidNote runs on your computer. This page says what stays on it, what leaves, when it leaves and how to turn it off.

## What stays on the computer

- Audio (the WAV file is optional), transcripts, minutes, notes, tasks, mind maps and Advisor comments stay in the DroidNote data folder, on this computer. During a recording, the last Advisor comments also go to OpenAI when you ask in Chat (see below).
- When you name a voice, DroidNote keeps a record of that voice to recognize the person in later recordings. This record does not leave the computer.
- Your OpenAI key and your calendar link, if you use them, stay on this computer. On Windows, they are encrypted by Windows itself. On other systems, they stay in the data folder without that encryption.
- There is no account and no sign-up. DroidWerk does not receive the content of your meetings or your key.
- With the Local models engine, audio and text of your meetings do not leave the computer. If you later turn on OpenAI, text of those meetings may go to it when the app looks it up: in Chat, in the minutes, in the task check and in the Advisor.

## What leaves and when

**Only with the OpenAI engine, which you choose and use with your own key.** These go to OpenAI, outside Brazil:

- the audio, to transcribe it, even if the WAV is not saved;
- excerpts of transcripts and minutes of this and other meetings, with speaker names, title and date, to write the minutes, check tasks and answer in Chat; during a recording, Chat also sends the last 10 minutes of the conversation, with speaker names, and the last Advisor comments;
- open tasks, with the owner's name;
- the notes you type and what you write in Chat;
- what you attach to the conversation or to Chat: excerpts of documents, web pages and YouTube videos, and images;
- the mind map title and topics, when you ask to reorganize it;
- names from your people list, when the app uses the text to find out who spoke.

**Advisor.** It is off by default and works only with the OpenAI engine. With it on, during the meeting, it asks OpenAI when someone asks you something, when you hesitate ("I don't remember"), when someone says a number, date or amount, when a question is left unanswered, when you tap "Support point" and, every 3 minutes, to review the subject. Up to 120 calls per meeting. Each call sends to OpenAI:

- the last minutes of the conversation text (up to 8), with who spoke shown as codes ([VOCÊ] for you, [P1]...), not names;
- a short summary of this meeting (subject, decisions, facts and open points), written by the Advisor itself and sent again in the next call. It stays only in the app's memory during the recording and is not saved;
- up to 4 excerpts (900 characters each) of the documents of this recording and of Chats focused on it, picked by the subject; the document name does not go, only a code ([doc1]);
- up to 6 excerpts (400 characters each) of earlier meetings, picked by the subject: decisions, minutes, tasks and speech, also of meetings recorded with local models, with the kind of excerpt and the meeting date. The title, the folder and who spoke do not go;
- up to 5 open tasks of this meeting series, without the owner's name;
- the last 4 comments it already showed in this meeting;
- the chosen tone and the text of your Advisor instructions (up to 500 characters).

In all these items, names from your people list are replaced by numbered codes ([P1], [P2]...), and amounts of money and long numbers by [valor1], [número1]... The same name or amount gets the same code in this meeting and in excerpts of earlier meetings. The map back to the real names and amounts stays on this computer, to show the comment. A name that is not in the list may go along. Excerpts with words about health, religion, politics, trade unions or sex life are stopped by a word list. The list does not catch everything.

**Search the internet.** It is off by default. With it on, the Advisor searches only public facts from outside your meetings, such as a law, a standard, a product version or a technical specification. It writes a short question and sends it to OpenAI, which searches the internet from it. The question is not sent if it has a name from your people list, a person code, an amount of money, a long number, a link or a word about health, religion, politics, trade unions or sex life. DroidNote does not know whether the subject is internal: a company, client or project name may go along.

**Other connections, with no meeting content.** When it opens, the app asks GitHub whether there is a new version. During setup, it downloads models from Hugging Face and Ollama. If you use the calendar or paste a link, the app reads that address. As with any internet access, these services see your IP address.

## What OpenAI does with what it receives

DroidNote is not the model provider. The [OpenAI privacy policy](https://openai.com/policies/privacy-policy) and its terms apply.

According to the [OpenAI page about API data](https://developers.openai.com/api/docs/guides/your-data), read on December 8, 2026: by default, data sent to the API is not used to train its models; and OpenAI may keep data in abuse monitoring logs for up to 30 days. This is what OpenAI says, and it can change. Check their page.

Deleting something in DroidNote does not delete what was already sent to OpenAI.

## Who is responsible

You decide what to record, for what purpose and with which engine. So the person who records is responsible for the meeting data: you, or the organization you record for. DroidWerk provides the program and does not receive this data.

## The other people in the meeting

DroidNote does not tell anyone. Telling them is your duty, before you record: say that the conversation is recorded and transcribed, for what purpose and, with OpenAI, that audio and text go outside Brazil. Anyone who does not want to be recorded must be able to say no.

The "Notice" button copies a ready text to paste in the meeting chat. With the Advisor on, the text already has a sentence about it. If you save someone's voice, tell that person.

If someone asks to see, correct or delete what you recorded, the request is for you.

## How to turn it off

- Everything that goes to OpenAI: choose Local models in Preferences, Transcription.
- Advisor: Preferences, Advisor, mode Off.
- Internet search: the "Search the internet" switch, in Preferences, Advisor.
- Automatic recording from the calendar: Preferences, Meetings.
- New version check: there is no switch. Without internet, it does not happen.

## How to delete

- A deleted conversation goes to the Trash and is removed for good after 30 days, while the app is open. "Delete forever" removes the transcript, minutes, notes, tasks and audio at once.
- In Preferences, Meetings, you set a period to delete old audio and transcripts. The app deletes them while it is open.
- "Forget voice" deletes the voice record of a person.
- On Windows, when you uninstall, check the option to delete the app data.
- Deleting here does not delete what was already sent to OpenAI.

## Contact

Questions about this page or about what DroidNote does with data: open an issue on the [repository Issues page](https://github.com/droidwerk/droidNote/issues).

That page is public. Do not paste meeting content, your key or another person's data there.

For what OpenAI does with data, contact OpenAI through its privacy policy.

---

Text reviewed by a DroidWerk AI compliance assistant. Review by a lawyer is pending.
