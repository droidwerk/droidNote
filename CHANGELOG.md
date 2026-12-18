# Changelog

All notable changes to DroidNote are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org).

`desktop/src-tauri/tauri.conf.json` is the version source of truth; the release
workflow bumps every copy of the number together and moves the **Unreleased**
section below into a dated release. Write entries here as you go; the release
notes on GitHub are built from them.

## [Unreleased]

## [2.8.0] — 2026-12-18

### Added
- "Quick help" in Ask, in the recording bubble and on the recording screen. One click and the Advisor looks at the moment: if someone asked you something, it gives you an answer you can say; if a fact is missing, it brings it back, with the source.

### Changed
- The Advisor now works as your partner in the meeting. When someone asks you something, it suggests your answer within seconds, using the conversation, the meeting's documents and your earlier meetings. When you can't remember something ("what was the deadline again?"), it brings back the fact. When a number, date or deadline said in the meeting doesn't match a written source, it shows what the source says. It is built to talk about the fact, not about the person who said it. Otherwise it stays quiet.
- The Advisor no longer answers small talk, greetings or questions about the meaning of everyday words, never repeats what was just said, and never shows an answer that only says it found nothing.
- Searching the internet, when you turn it on, is now meant only for public facts from outside your meetings, such as a law, a standard or a product version. Small talk is never searched. The search receives only a rewritten question: names from your people list and amounts are not sent, but a company, client or project name may go along.
- New Advisor comment types: "An answer for you", "You may need this", "Check this fact" and "Worth a look". In the bubble over the call, "Check this fact" shows only its title; the full text stays in the main window. Comments from earlier versions stay as they were.
- With the Advisor on, these also go to OpenAI, outside Brazil: up to 6 excerpts of your earlier meetings on the same subject, with the date of the meeting, a short summary of the meeting in progress and up to 5 open tasks of the series, without who owns them. Names from your people list and amounts are replaced by codes; the title, folder and speakers of the earlier meetings are not sent. PRIVACY.md lists everything that goes. The Advisor makes more calls than before, so it costs more on your own OpenAI key.

### Removed
- The "What do I say now?" button. "Quick help" replaces it.
- The fixed notices "A question was left unanswered" and the answer to an unanswered question taken only from the internet.

## [2.7.0] — 2026-12-11

### Added
- "What do I say now?" in the live bubble. It reads the last 10 minutes of the conversation with who said what, finds the last question asked to you, even when the transcript got your name wrong, and gives you a ready line (Say / Why / If they push back) based on the conversation and the meeting's documents, with sources. Each meeting has one conversation in the bubble. As in Chat, the question, the last 10 minutes of the conversation with speaker names, the document excerpts and the last Advisor comments go to OpenAI, outside Brazil. Works with the OpenAI engine.

### Changed
- The Advisor now listens along with you. It checks for a suggestion about every 90 seconds (it was about 5 minutes), reads the meeting's documents and, when someone asks you something, suggests your answer within seconds. It talks to you and never gives orders to the group. A question asked to another person is not treated as yours.
- Cost on your own OpenAI key goes up to about US$ 0.06 per hour of meeting (it was well under 1 cent). Answers to "What do I say now?" think a little longer, 1 to 3 seconds more. Each answer to "What do I say now?" is charged separately on your key, as a Chat question, outside that hourly cost.
- With the Advisor on, up to 8 minutes of conversation, with who spoke shown as codes ([VOCÊ], [P1]) and not names, and up to 4 excerpts of the meeting's documents go to OpenAI, outside Brazil. Names from your people list and amounts are masked; a name that is not in the list may go along. PRIVACY.md, in the repository, lists everything that goes.
- Answers that searched the internet show their source again.

### Fixed
- The Voices panel no longer fills up with short "Voice N" lanes. A short piece of speech goes back to the voice that said it, and the speech of a voice that was recognized or that you named, yours included, no longer passes to someone else.
- Text documents (.md, .txt) with accents are read correctly.

## [2.6.3] — 2026-12-10

### Fixed
- Voices panel while you record: no voice drops off mid-conversation, after a new analysis or when you stop. A voice split in two by mistake no longer shows up as an extra speaker that then vanishes, and the names in the transcript no longer switch with each new analysis.
- A voice you named, or one DroidNote recognized from a saved voice, keeps all of its speech in every new analysis. It no longer merges into another voice, and its speech comes back to it even when a new analysis groups it with another named person or folds part of it into a new group.
- The menu for naming who speaks, in the transcript, now stays open, keeps its place and keeps what you typed while you scroll its list, resize the window or new live speech arrives. It opens with keyboard focus inside and gives focus back to the speaker label when it closes.
- "Apply to the whole voice" in that menu now works. Checked, naming a turn names every part of that voice and DroidNote learns the voice; unchecked, it names only that turn.

## [2.6.2] — 2026-12-10

### Fixed
- The app no longer fails to start on some Windows PCs after installing. The background engine could crash with "Unable to configure formatter 'default'" when it was started outside the app, for example by an antivirus that checks new programs.
- Preferences: Refresh list no longer discards a model choice you have not saved yet.

### Changed
- Setup now says, where it installs Ollama and while it installs, that you need no Ollama account and no terminal, and that you can close the Ollama window if it opens. DroidNote installs Ollama and downloads the model by itself.
- On a PC with less than 8 GB of free memory or no NVIDIA graphics card, setup now says that the OpenAI API with your own paid key is usually faster and more accurate there, and that the audio and text then go to OpenAI. Local models stay selected, without the Recommended label on that PC.
- The tour step about recording says the tour records and downloads nothing. The message about the missing transcription model now says DroidNote downloads it by itself in the background and that you do not need to record or click anything.
- The welcome window says where to open the tour again: the full tour is in Help, and the ? at the top of each screen shows the tour of that screen.

## [2.6.1] — 2026-12-08

### Added
- The Advisor now suggests what to do based on the conversation in progress. It reads the last minutes of the call and shows one suggestion or stays silent, at most about once every 5 minutes. Suggestions show only in the main window, never in the bubble over the call.
- "Relevant comment?" After the meeting, the Advisor tab asks Yes or No on each comment. Your No answers make the Advisor show similar comments less often in the next meetings, and a record from another meeting marked No is not shown again. The answers stay only on this computer and never go into the exports, and a comment marked No is left out of the exports. "Forget what the Advisor learned", in Preferences, Advisor, deletes the answers; the comments stay in the meetings.
- A privacy page in the repository, PRIVACY.md (English) and PRIVACY.pt-BR.md (Portuguese). The privacy screen in the app links to it and to the GitHub page for questions. That GitHub page is public, so do not paste meeting content there.

### Changed
- The Advisor works only with the OpenAI engine. With another engine it stays visible and says what it needs to work.
- The Advisor recalls another meeting only when the subject is the same. It ranks earlier meetings by the words and themes that were said, ignores generic phrases, and asks the OpenAI model to confirm that the record is useful now before it shows. The same record is not shown twice.
- There is no fixed number of comments per call any more. Waiting times between comments and the spending limits per meeting and per day keep the pace.
- While you record, the Advisor sits in a bar at the bottom of the recording screen, covering nothing, with one main action per comment and the others grouped. After the meeting, the Advisor tab shows a timeline and one comment at a time.
- Comments now show their whole text, with no "…" in the bar, the list or the reader. Comments saved by earlier versions stay as they were stored.
- With the Advisor on, these go to OpenAI during the meeting, and the privacy text in the app lists them: the last minutes of the conversation text without saying who spoke, the meeting title, up to 3 suggestions already shown in this meeting, up to 3 lines of earlier meetings that may be on the same subject, including meetings recorded with local models, and the questions it answers or searches, whole, with your Advisor instructions when it answers without searching. Names from your people list are replaced by [name], and a question that names someone from the list is not sent. Lines about health, religion, politics, trade unions or sex life are not sent; this works with a word list, which does not catch everything.

### Fixed
- "Search the internet" now answers when it is useful: the answer waits 15 seconds instead of being blocked by an earlier comment on the same question, a source that points to the same page is accepted, and a question that was not sent can be tried again.
- A question is no longer held back because one of its words only starts like a pronoun, such as "theme" starting like "them", or "contrato" and "conta" in Portuguese.
- The "what's new" window now shows after an update, with the news of the exact version you installed.

### Removed
- The "Maximum comments" setting of the Advisor.
- The Advisor with local models, for now.

## [2.6.0] — 2026-12-04

### Added
- A new start screen, "Today". The app opens on it and shows your upcoming meetings, your open tasks, the latest conversations and one "Record now" button. The arrow beside the button picks Meeting, Lecture or Dictation and opens "Prepare recording". When a calendar meeting starts within 15 minutes, the recording takes its name.
- Tasks can tick themselves: when someone says in a call that an older task is already done, DroidNote marks it as done after the note is written. The Tasks page lists these under "Ticked by the meeting", with the sentence that was said and an Undo. A task you reopen is not ticked by a call again.
- When the call only suggests a task is done (another person reports it, the report is partial, or a light local model is in use), the task stays open and the Tasks page lists it under "To confirm" with the sentence that was said: "Mark done" ticks it and "Not done" keeps it open and stops the suggestion for that task.
- The Advisor, a new tab in Preferences. It comes switched off and shows that on the recording screen and in the bubble, with a button to its settings. In "Only when I call it" you can ask about the call from the recording screen too, and the recording notice gains one sentence about it. It only talks about the conversation and does not assess people.
- The Advisor can now comment by itself ("Comments on its own") or only take notes ("Only notes"). It points out a question nobody answered, an earlier task not yet mentioned, the time running out before the planned end, and, if you turn it on, that you have been talking for a long time. Comments show as a short balloon on the recording screen and in the bubble, stay with the meeting in an "Advisor" tab and under the minutes, go into the exports, and can be deleted one by one. "Anything worth noting now?" checks on request. While you are on another screen, the recording notice at the top counts new comments.
- The Advisor now recalls your earlier meetings. When a question in the call matches a decision, a line of the minutes, a task or something said in another recorded conversation, it shows that record with the meeting name and date and an "Open meeting" button; when a number said now differs from a written record, it shows what the record says. This runs on your computer with no AI model, works for conversations in Portuguese, English and Spanish, and has two new switches in Preferences, both on. In the bubble, a record of another meeting shows only "There is a record from another meeting about this." and the text opens on click. These comments are never exported, and they disappear when their source meeting goes to the trash or changes. The recording notice now says the assistant looks up earlier meetings.
- The Advisor can now answer a question nobody answered in the call, with the AI model you already use: the one on this computer or OpenAI. The answer shows with its kind name, like every other comment, under "Automatic comments. They can be wrong." A new switch, "Search the internet", available only with the OpenAI engine and off by default, answers from an OpenAI web search instead and shows a "Source" button that opens the page in your browser; its hint gives the price (about US$ 0.02 per search on your OpenAI account) and the limits per meeting and per day, and with it on the recording notice says that questions may be searched on the internet. "Your instructions", "Tone" and "Length" shape the answer. On a computer without a video card of at least 6 GB, or with little memory, the local answer stays off so the transcript does not slow down.
- The "Memory" tab of a call now shows a "Previous meeting" card with the summary and the decisions of the last related conversation. While you record, a small dot on the tab tells you there is something from the previous meeting to read.

### Changed
- "Live" is now only the recording screen. While you record, the menu shows "Recording" with the elapsed time. With nothing recording, the same screen is "Prepare recording", where language, note template and sound sources are set.
- The side bar is shorter: Today, Conversations, Tasks and Chat on top, and one "Options" button at the bottom with Preferences, Help and the choice between Local models and OpenAI.
- "Recent" keeps meetings that repeat together. Click the name to open the latest one, or the arrow to see the dates. Recordings that happened once sit under "One-off", and "See all" opens Conversations.
- The side bar closes by itself while Conversations is open, to give the list more room. Open it there once and it stays open.
- The Tasks page has one person filter in place of the row of names, with a search when there are many people. It opens on your own tasks when your name is set on the microphone.
- "Upcoming meetings" is shorter: a meeting opens only when it has open tasks, and it shows only those tasks. The summary of the previous meeting moved into the call.
- When a call ends, the Live screen goes back to its clean start and the conversation you just recorded opens by itself, if you were on Live. A note you were still typing is kept.
- The privacy text now says that, with the OpenAI API on, transcript excerpts are also sent for the task check, together with the text and owner of open tasks from earlier conversations.
- The bubble's meeting panel opens larger, so comments, quick questions and their sources fit without scrolling as much. Drag its edge to make it bigger or smaller; it opens at that size the next time.

### Fixed
- The end of the transcript now appears on the conversation page without a reload, also when automatic notes are turned off.
- The local transcript no longer repeats a short phrase over and over when the speech recognition gets stuck in a loop.
- When DroidNote's local service does not answer for a moment (for example while it restarts), the app tries a read once more and then shows a clear message instead of "Failed to fetch".

## [2.5.0] — 2026-11-26

### Added
- Calendar meetings can now record by themselves: DroidNote starts recording when a calendar meeting begins. Users who update with a calendar already connected are asked first; it is never turned on silently. Calendars that only show "Busy" blocks are skipped unless you turn on "Also record blocks marked only as Busy".
- When the scheduled time of a meeting ends, the mini window asks "The time for this call is over, keep recording?". With no answer and nobody speaking for 2 minutes, it stops and writes the note; if people are still talking, it keeps recording.
- The mini window is now a slim capsule with a live sound level and the elapsed time, easy to see on dark and light desktops.
- Archive and trash for conversations: archive, move to trash with Undo, select several at once, restore from the trash, and delete for good. The trash empties itself after 30 days.
- Chat modes: the mode now belongs to each chat (a new chat starts in normal mode) and shows as a chip you can remove. Study answers keep the practice answers hidden until you open them. Commands such as /flashcards and /exam now cover the whole conversation.

### Changed
- Time in pause (yours or the automatic one after silence) no longer counts in the timer, the conversation length, the export or the note.
- Answers in the chat show at most three source numbers per line, picking the ones closest to the sentence.

### Fixed
- The chat now reads the whole meeting, not only its first minutes, finds what you said by searching for relevance, and knows which speaker is you.
- "Failed to fetch" no longer shows where the audio player sits while a meeting is recording; the player appears by itself when the recording ends.
- The mini window no longer disappears after minimizing more than once, stays above other always-on-top windows such as meeting toolbars, and shows the silence question even when the main window is behind other apps.
- Background noise no longer resets the silence timer, so "Is the meeting still going on?" appears reliably.
- If the local model stops in the middle of an answer, the chat now keeps what was already written and shows a message, instead of waiting forever.
- Solve mode no longer writes a plan when no conversation or document covers the question; it asks you to pick one.
- Deleting a conversation for good now also removes its audio file from the computer.

## [2.4.2] — 2026-11-23

### Added
- "Upcoming meetings" on the home screen can now be collapsed with the arrow in its corner, and it stays collapsed the next time you open DroidNote.
- When nothing is scheduled in the next 36 hours, "Upcoming meetings" now shows when your next meeting is.

### Fixed
- The Outlook steps in "Where do I find this address?" now say to publish the calendar with "Can view all details". With "Can view when I'm busy", meetings arrive only as "Busy", with no title or guests.
- Testing a calendar link now warns you when the link only shows busy times, and tells you how to publish it again with all details.

## [2.4.1] — 2026-11-23

### Fixed
- First-time setup now resumes by itself: if DroidNote closes while it is downloading the transcription or note models, it picks up again the next time you open it.
- "Is the meeting still going on?" now also appears when only music is playing on the computer. Before, a song with vocals counted as speech and the question never came.
- Start with Windows now opens the DroidNote window instead of keeping it hidden in the tray.

### Removed
- "When a conversation starts: Ask / Record / Nothing" is turned off for now, together with the "A conversation started. Record?" card, because it did not work reliably.

## [2.4.0] — 2026-11-19

### Added
- Start with Windows: DroidNote can open by itself when you sign in, hidden in the tray (Preferences → Meetings → "Start with Windows").
- Meeting bubble: a small floating bubble shows whether DroidNote is recording (grey idle, orange recording, amber when it has a question). One click opens the meeting panel (live transcript, ask, context, "Mark", note, stop); Esc or "Collapse" turns it back into the bubble.
- The bubble appears when you minimize or close the main window, so the app stays one click away.
- When a meeting app takes the microphone, the bubble asks "A conversation started. Record?" and goes away after 20 seconds.
- "Is the meeting still going on?": after 5 minutes without speech, or with only music, during a recording, DroidNote asks whether to continue or end and generate the note. With no answer in 2 minutes the recording pauses by itself; nothing is deleted.
- Pause and resume a recording.

### Changed
- Closing the main window keeps DroidNote running in the tray; "Quit" in the tray menu closes it.
- The separate mini window is replaced by the bubble, and the "Open the mini window when recording" option was removed.
- Meeting detection options are now "Ask / Record / Nothing".

## [2.3.2] — 2026-11-13

_No notes were written for this release._

## [2.3.1] — 2026-11-13

### Added
- Chat context with several conversations: pick them with "Choose conversations" (search, last 7 or 30 days, folder); the answer uses only those, a line above the box says how many, and the pick is saved on the chat and restored when you reopen it.
- Chat: Stop button (the partial answer is kept and marked as interrupted), rename a chat, "Try again" after an error without repeating the question, "Generate again" on the last answer, history grouped by Today, Yesterday, 7 days and Earlier.
- Full guided tour in 9 chapters (41 steps): chapter picker, skip a chapter, resume where you stopped, and a "?" on each page to replay its chapter. It never clicks, records or changes settings for you.
- Help tab: a plain-language manual, keyboard shortcuts and frequently asked questions.
- Welcome dialog shown once on a fresh install, in the install language, and a release-notes dialog shown once per version to users who updated.
- Key safety seal in Preferences: the OpenAI key stays on this PC, encrypted by Windows, and only goes to OpenAI.

### Changed
- Chat leaves beta. When conversations are selected, search, citations and the conversation list are limited to them; with none selected the chat uses all conversations.
- Series memory follows the folder: a meeting in a folder links only meetings of the same folder, and each linked meeting shows why (same folder, similar title, same people).
- The conversation tab "Document" is now "Ata"; the chat uses "New chat" and "Choose conversations".
- Time stamps in answers link to the right meeting when several are in context.
- Tasks show relative due dates anchored to the meeting date ("Tomorrow · 13/11") and filter by one person per button.
- The mind map opens with the main branches, fitted and using the full width.
- The engine switch in Preferences applies at once, like the one in the sidebar. OpenAI prices were replaced by a link to OpenAI's pricing page.
- Readability: higher-contrast text and buttons, a visible keyboard focus ring, tabs that move with the arrow keys.
- The recording notice mentions OpenAI and a transfer outside Brazil when the cloud engine is on.

### Fixed
- The chat answered with excerpts from every conversation even when one was selected.
- The "Who spoke when" timeline now marks a long final silence instead of looking empty.

## [2.3.0] — 2026-11-03

### Added
- Chat answers render Markdown properly: tables, headings, lists, links, and math with LaTeX (`$...$` inline, `$$...$$` blocks) through KaTeX, all offline.
- Chat citations: every excerpt the assistant used is numbered, a `[n]` in the answer is a chip that opens the recording at that exact moment, and the sources footer lists one entry per recording or document instead of one per excerpt.
- Chat modes behind a gear button: Normal, Quick (short answer, half the context, faster on a local model), Study (from the intuition up, with recap and practice questions) and Solve (a technical problem gathered from meetings, documents and links, ending in a ready-to-paste prompt for Claude Code, Codex, Cursor or any coding agent, with a "Copy prompt" action). A "sources only" switch keeps the model from using general knowledge, and a scope picker limits the question to the focused recording, the last 7 or 30 days, or the recordings with a given person or tag.
- Slash commands in the question box (`/summary`, `/tasks`, `/decisions`, `/glossary`, `/flashcards`, `/exercises`, `/one-page`, `/exam`); the four study ones also appear as chips when a recording is focused.
- Save an answer: as a note of the recording, as tasks (one per list item), or as PDF, Word or Markdown with the DroidNote look.
- Charts: when numbers from the sources call for it, the assistant emits a `chart` block and the chat draws a bar or line chart (with a values table), no external library.
- Images in the chat: a photo of the board or a slide screenshot goes with the question (picked, dropped or pasted), downscaled on the device, read by a vision-capable model (Gemma 4 locally, or OpenAI) and kept with the message. A model without vision gets a clear message.
- Links as sources: attach a web page (its text) or a YouTube video (its captions, or a local Whisper transcription of the audio when there are none, via yt-dlp). A URL pasted alone into the empty question box is attached directly.
- Export a recording as the note only or the transcript only, in Markdown, PDF or Word, besides the full JSON.

### Changed
- Backend packages are installed from `backend/uv.lock` with uv (`uv sync --frozen`) in the installer build, the release workflow and `dev.ps1`, so every build ships the same versions. Pillow, urllib3, certifi and filelock minimums raised past their open CVEs.
- The web reader identifies itself as DroidNote with its version and project address instead of imitating a browser (Wikipedia and others refuse the latter).

### Fixed
- The "In the room" list starts empty on every new recording and a finished recording no longer lends its participants to the next one; a chosen "You on the microphone" is never replaced by a single participant, so the microphone stops being attributed to the other person in a two-person call.
- PDF export failed with "Failed to fetch": the packaged backend excluded Pillow, which reportlab imports. Pillow and reportlab are now bundled, and a server error reaches the app as a readable message with CORS headers instead of a network failure.
- Markdown styles in the chat never loaded because a stray script had been pasted into `assist.css`.
- Security: the link reader refuses loopback, link-local and credentialed URLs; the export "Save" dialog and the file write now run in Rust, so the interface never supplies a disk path and the webview lost its dialog permission; chat links open in the system browser; the content policy allows the chat's image thumbnails.

## [2.2.10] — 2026-10-30

### Added
- Preferences › Capture: "I use headphones". With headphones the meeting audio never reaches the microphone, so the echo filter is switched off and nothing you say is cut. Without it, the filter that keeps the speaker from being transcribed as you could also drop your own voice while the other side was talking.

### Fixed
- Voice recognition no longer labels two different voices as the same person, nor two people as one voice. A saved voiceprint used to link a whole voice to a person on the strength of a single matching window, and the link was then written back as if you had named the voice; now a person can be one voice per meeting, the link needs the whole voice to match the voiceprint, automatic matches are recomputed on every pass instead of being stored, and only the names you give are kept. Two voices are also no longer merged when their voiceprints are as close as 0.45 (real calls had two people at 0.51); the threshold is 0.55. Voiceprints learn only from clear, confident speech (at least 1 s and 0.5 confidence), so a wrong label no longer pollutes a person's voiceprint for the next meeting.

## [2.2.9] — 2026-10-30

_No notes were written for this release._

## [2.2.8] — 2026-10-30

### Changed
- OpenAI transcription now uses `gpt-transcribe`, the current speech-to-text model (US$ 0.0045/min), with the language sent as a `languages[]` hint and the detected language read back from the response. The deprecated `gpt-4o-transcribe`, `gpt-4o-mini-transcribe`, `gpt-4o-mini-transcribe-2025-12-15`, `gpt-4o-transcribe-diarize` and `whisper-1` (OpenAI shuts them down on 2027-02-26) are gone from the list; a saved preference that still names one of them switches to `gpt-transcribe` on the next start, with nothing to do. Who said what keeps coming from the local voice engine, as before. The realtime models (`gpt-live-transcribe`, `gpt-realtime-whisper`) only exist in OpenAI's realtime sessions, which the app does not use.
- OpenAI minutes, chat and mind map now use `gpt-6-luna` by default (US$ 0.10 / 0.50 per million tokens, cheaper than the old `gpt-4o-mini`), with `gpt-5.6-luna` and `gpt-5.6-terra` as the other choices. `gpt-4o-mini`, `gpt-4.1-mini` and `gpt-4o` (OpenAI shuts them down on 2027-01-14) are gone from the list; a saved `gpt-4o-mini` or `gpt-4.1-mini` becomes `gpt-6-luna` and a saved `gpt-4o` becomes `gpt-5.6-terra` on the next start. Requests ask for no reasoning (`reasoning_effort: none`) so the minutes come back as fast and as cheap as before, and a generation parameter the model rejects is dropped and the request retried instead of failing the minutes.

### Fixed
- Voices no longer vanish, swap names or merge mid-meeting. The periodic regrouping estimated a different number of voices on every pass (3, 5, 3, 5…) and rewrote every label each time; now a new count only takes effect once it repeats on two consecutive passes, two voices that belong to different people are never merged (a group that mixes them is split again), and a named voice absorbed by an unnamed one keeps its name.
- Someone who joins a call speaking in short sentences gets their own voice. Short pieces that match nobody now add up until they found a voice (2.5 s), instead of being glued to the most similar existing voice for the rest of the meeting.
- `install.ps1` run from a terminal inside a packaged app (the Claude desktop app is one) now installs through a small `install.cmd` opened by Explorer instead of a scheduled task, so DroidNote lands in your real profile with its Start menu and *Settings › Apps* entries.

## [2.2.7] — 2026-10-30

_No notes were written for this release._

## [2.2.6] — 2026-10-30

### Added
- Install without clicks: `install.ps1` downloads the latest release, verifies its SHA-256 and installs silently; the first start skips the wizard and prepares the recommended local models. One-line commands for Claude Code, Codex, Gemini, Copilot and Cursor in the README, with a machine-readable list for the website.
- Repository: AGPL-3.0 license with trademark and third-party notices, English and Portuguese READMEs with screenshots, this changelog (now the source of the release notes), contributing, support and security guides, issue and pull request templates, roadmap and release docs.
- Mind map tab built from the minutes (topics, decisions, actions, open items, material, "since last time"), with every leaf linked to the speech, editing saved per meeting, "Rebuild from minutes" and "Reorganize with AI". Export as PNG or Markdown outline.
- Memory across meetings: meetings with the same title or people form a series; the Memory tab shows what was decided and what stayed open before a meeting, and what was resolved, changed or is new after it. Resolved items can close their tasks in one click.
- Context tab: attach agenda, slides or contracts to a meeting; the minutes and the chat use them.
- Notes get their own side tab; the Document tab shows only the AI minutes.
- OpenAI key walkthrough in Preferences and in the setup wizard; plain-language description for every model, local or cloud.
- Setup wizard shows a "Your computer" analysis (RAM, graphics card, free disk) and explains the recommended models.
- Markdown rendering in chat answers and in the mini console.
- Session documents are searchable by the chat when the meeting is in focus.

### Changed
- Local model catalog: Gemma 4 (E2B/E4B/12B/26B) and Qwen 3.6 35B-A3B replace the previous defaults; the default is chosen by RAM and, when there is a graphics card, by what fits in its memory.
- OpenAI transcription list: `gpt-4o-mini-transcribe` is the default; `gpt-4o-mini-transcribe-2025-12-15` and `gpt-4o-transcribe-diarize` added. The diarize model's speaker cuts feed the voice engine so quick exchanges inside one window are split.
- PDF and Word exports redesigned with the DroidNote look: orange title, metadata line, ruled sections, bullets, mono timestamps, footer.
- Preferences › Engine with far less text; consent and mini-console buttons moved to the live page header.
- Library, chat rail and page headers adapt to windows between 760 and 1180 px.

### Fixed
- PDF export failed with "Failed to fetch" (missing import on the server).
- Ollama requests opened the model's full context window (131k tokens on Gemma 4), which filled the graphics card and slowed generation to ~3 tokens/s; the context is now sized to the request (69 tokens/s on the same card).
- Slow-but-progressing local models no longer die at a 3-minute timeout; only a model that stops responding does.
- Calendar (ICS) fetch crashed on redirects because the private-address guard was synchronous.
- Minutes whose overview came back as a list of sentences showed Python brackets.
- File names suggested for exports contained `/` and `:` from the meeting title, which Windows rejects.
- Translations for model ids with dots (`gpt-4.1-mini`, `qwen2.5:3b`) never resolved.
- Attachments stayed locked to a chat whose first question failed.
- Repeated lines in minutes (topics, highlights, decisions) and duplicated tasks between manual and AI-created ones.

### Removed
- Flowchart ("relations" and "flow" diagrams) — replaced by the mind map.

## [2.2.5] — 2026-10-29

### Added
- Live "speaking now" badge recognises known people by voiceprint before the transcript arrives.
- `Ctrl+K` search covers notes, minutes and tasks, not only the transcript.

### Changed
- Voice engine tuned on real recordings: fewer phantom voices, far less relabelling during a meeting, faster regrouping in the first minute.

## [2.2.4] — 2026-10-28

### Added
- Documents attached to the chat (PDF, Word, Excel, CSV, text) with per-page citations.
- Floating menus (language, sources) open downward and scroll instead of clipping.

### Removed
- Folder sidebar and session tag chips in favour of the library folders.

## [2.2.3] — 2026-10-28

### Added
- Notes typed during the recording, pinned to the moment of speech, with kinds (decision, task, important, question) that guide the minutes.
- Task center: actions from the minutes become tasks with owner and due date; manual tasks; done state kept across regenerated minutes.
- Calendar brief: upcoming meetings from an ICS address with what stayed pending from similar meetings.

## [2.2.2] — 2026-10-19

### Changed
- Maintenance release: dependency and build updates.

## [2.2.1] — 2026-09-10

### Fixed
- Hardened `.gitignore` so audio, transcripts and API keys can never enter the repository; build paths cleaned.

## [2.2.0] — 2026-09-10

### Fixed
- Chat answers in the interface language, regardless of the transcript or question language.
- Model downloads trust the Windows certificate store (proxies and HTTPS-inspecting antivirus).

### Added
- Architecture and development guides; repository README.

## [2.1.0] — 2026-09-10

### Added
- In-app update notice when a new release is published.

## [2.0.1] — 2026-09-10

### Fixed
- Stability fixes after the 2.0.0 launch.

## [2.0.0] — 2026-09-10

### Added
- Chat over the captured sessions, with sources.

## [1.0.1] — 2026-09-09

### Fixed
- First-run fixes after 1.0.0.

## [1.0.0] — 2026-09-09

### Changed
- ASR setup and error handling reworked for the first public release.

## [0.1.0] — 2026-09-08

### Added
- First version of the DroidNote Windows app: capture, local transcription, minutes.

[Unreleased]: https://github.com/droidwerk/droidNote/compare/v2.8.0...HEAD
[2.8.0]: https://github.com/droidwerk/droidNote/compare/v2.7.0...v2.8.0
[2.7.0]: https://github.com/droidwerk/droidNote/compare/v2.6.3...v2.7.0
[2.6.3]: https://github.com/droidwerk/droidNote/compare/v2.6.2...v2.6.3
[2.6.2]: https://github.com/droidwerk/droidNote/compare/v2.6.1...v2.6.2
[2.6.1]: https://github.com/droidwerk/droidNote/compare/v2.6.0...v2.6.1
[2.6.0]: https://github.com/droidwerk/droidNote/compare/v2.5.0...v2.6.0
[2.5.0]: https://github.com/droidwerk/droidNote/compare/v2.4.2...v2.5.0
[2.4.2]: https://github.com/droidwerk/droidNote/compare/v2.4.1...v2.4.2
[2.4.1]: https://github.com/droidwerk/droidNote/compare/v2.4.0...v2.4.1
[2.4.0]: https://github.com/droidwerk/droidNote/compare/v2.3.2...v2.4.0
[2.3.2]: https://github.com/droidwerk/droidNote/compare/v2.3.1...v2.3.2
[2.3.1]: https://github.com/droidwerk/droidNote/compare/v2.3.0...v2.3.1
[2.3.0]: https://github.com/droidwerk/droidNote/compare/v2.2.10...v2.3.0
[2.2.10]: https://github.com/droidwerk/droidNote/compare/v2.2.9...v2.2.10
[2.2.9]: https://github.com/droidwerk/droidNote/compare/v2.2.8...v2.2.9
[2.2.8]: https://github.com/droidwerk/droidNote/compare/v2.2.7...v2.2.8
[2.2.7]: https://github.com/droidwerk/droidNote/compare/v2.2.6...v2.2.7
[2.2.6]: https://github.com/droidwerk/droidNote/compare/v2.2.5...v2.2.6
[2.2.5]: https://github.com/droidwerk/droidNote/compare/v2.2.4...v2.2.5
[2.2.4]: https://github.com/droidwerk/droidNote/compare/v2.2.3...v2.2.4
[2.2.3]: https://github.com/droidwerk/droidNote/compare/v2.2.2...v2.2.3
[2.2.2]: https://github.com/droidwerk/droidNote/compare/v2.2.1...v2.2.2
[2.2.1]: https://github.com/droidwerk/droidNote/compare/v2.2.0...v2.2.1
[2.2.0]: https://github.com/droidwerk/droidNote/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/droidwerk/droidNote/compare/v2.0.1...v2.1.0
[2.0.1]: https://github.com/droidwerk/droidNote/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/droidwerk/droidNote/compare/v1.0.1...v2.0.0
[1.0.1]: https://github.com/droidwerk/droidNote/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/droidwerk/droidNote/compare/v0.1.0...v1.0.0
[0.1.0]: https://github.com/droidwerk/droidNote/releases/tag/v0.1.0
