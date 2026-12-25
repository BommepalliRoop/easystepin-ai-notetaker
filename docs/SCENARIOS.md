# What can happen, and what the app does

Each row names the automated test that checks it. `pytest` fails if a test named here no longer exists.
Outside services are simulated in these tests. **What only real recordings and accounts can prove is listed at the end.**

## Everything goes right

| Scenario | Result | Checked by |
|---|---|---|
| Upload a recording | Transcript with speakers, summary, decisions, tasks with owner and date, open questions | `test_full_flow_and_access_control` |
| Ten people in one meeting all turn recording on | One notetaker joins, and all ten share one record | `test_ten_attendees_late_joiner_reschedule_and_cancel` |
| A recurring call on the same link | One record for each call | `test_recurring_calls_on_one_link_get_one_record_each` |
| A team reuses one Teams link for several meetings a day | Each meeting gets only the recordings begun in its own calendar time | `test_a_recording_stopped_and_started_again_is_joined_in_order` |
| A Zoom meeting recorded to the Zoom cloud, with no Recall.ai key | No bot joins. Once Zoom has prepared the recording, its sound-only file is downloaded into one record for all attendees, with the speakers' names from Zoom's transcript. Never the recording of another call held on the same link | `test_zoom_cloud_recording_is_fetched_without_a_bot` |
| A Google Meet meeting recorded in Meet, with no Recall.ai key | No bot joins. Once Meet has saved the recording to the organiser's Drive, its sound is downloaded into one record for all attendees, with the speakers' names from Meet's transcript. Moved or cancelled: the record follows | `test_meet_recording_is_fetched_from_the_organizers_drive_without_a_bot`, `test_meet_meeting_without_a_bot_moves_cancels_and_says_why_nothing_came` |
| The meeting is moved or cancelled | The notetaker follows | `test_ten_attendees_late_joiner_reschedule_and_cancel`, `test_move_too_close_to_the_start_replaces_the_bot` |
| People are named | S1 and S2 get the names the meeting showed. From speech alone, only with a line that proves it | `test_speakers_get_the_names_the_meeting_showed`, `test_speaker_names_need_evidence` |
| Hindi, Telugu and Hindi-English speech | Words stay whole in search and in the checks on the notes | `test_hindi_and_telugu_words_stay_whole` |
| A company uses its own AI provider and key: Claude, GPT, Gemini, DeepSeek, Qwen, Mistral, Groq or OpenRouter | Checked with a small call when saved. Its notes go to that provider with its key. The key is kept encrypted and never shown | `test_an_organisation_can_use_its_own_ai_provider_and_key` |
| The server runs on any of those providers | Each gets its own address, key, output limit and reply format, and its cache reads are counted the way it reports them | `test_each_provider_gets_its_address_key_limit_and_reply_format` |
| "When is the release?" across all meetings | An answer that cites the exact line, from meetings you can open only | `test_answers_across_meetings_cite_the_exact_line` |
| Search for words someone said | Each result opens the line that says them, also inside a long turn or in another form of the word ("fixing" finds "fix") | `test_search_opens_the_line_that_says_it` |
| Tasks left over from last time | Shown on the next meeting of the same group only | `test_open_tasks_carry_over_only_within_the_same_group` |
| Someone waits for their notes, or uploads ten recordings at once | Each step shows as it happens, with how many recordings are ahead and how much silence was removed. Each recording shows its file name until the notes give it a title | `test_progress_shows_each_step_while_it_happens`, `test_progress_shows_the_notetaker_recording_being_fetched` |
| Download the notes | Word and Markdown. Print or PDF comes from the browser | `test_word_export` |
| The notes are emailed | From the owner's own Outlook mailbox when they signed in with Microsoft, and by the server's mail (SMTP) for anyone else | `test_notes_go_out_from_a_microsoft_users_own_mailbox_and_by_smtp_for_anyone_else` |

## Disturbances in the recording

| Scenario | Result | Checked by |
|---|---|---|
| One person is much quieter, or the whole recording is | Nothing they say is cut out with the silence | `test_quiet_people_are_not_cut_out` |
| Long silences, also at the start or end | Removed before paying for speech-to-text; the times still match the player | `test_silence_trim_and_timestamp_mapping`, `test_recording_that_starts_and_ends_silent` |
| Nobody speaks | "No speech was detected", and no AI charge | `test_silent_recording_costs_nothing_and_says_so` |
| Noise makes speech hard to follow | The page says the recording was hard to hear and to check names, numbers and dates | `test_company_terms_reach_speech_to_text_and_the_notes` |
| The connection drops, the server restarts or the tab is closed during an upload | It goes on where it stopped. After closing the tab, choose the same file again within a day | `test_interrupted_upload_continues_where_it_stopped` |
| A recording of more than 10 hours, or a damaged file that claims to be | Not sent to speech-to-text, and the page says to split it | `test_endless_recording_is_refused` |
| A video file | Only its sound is read, so it is ready as fast as plain audio | `test_picture_of_a_video_is_never_decoded` |
| A file that is empty, damaged or not a recording | Refused at upload with the reason, and not kept | `test_unreadable_upload_is_refused_and_not_kept`, `test_files_without_readable_sound_are_refused` |
| A recording that was cut off, or has gaps or no length | Everything that is there is used | `test_cut_off_recording_is_measured_by_what_is_really_there`, `test_recording_with_a_gap_in_its_timestamps`, `test_browser_recording_without_a_length_in_its_header` |
| The call drops halfway | The part that was recorded becomes notes | `test_call_that_crashed_halfway_keeps_what_was_recorded` |
| Someone stops recording and starts it again, in Teams, Meet or Zoom | Every part is fetched and joined in order, so no part of the meeting is missing. People who speak in a later part are named at the right moments: each part's length is measured, as a service's own times can be seconds off. Zoom's several videos of one part give its sound once | `test_a_recording_stopped_and_started_again_is_joined_in_order` |
| Everyone leaves a Zoom meeting and it is started again | On a scheduled meeting's own link, the recording is fetched once the booked time is over, as Teams' is, and a call started again within it is joined in. In a personal room, or on a link with no fixed time, only the first call is taken, as soon as it is ready: the next call may be another meeting | `test_a_zoom_meeting_started_again_is_joined_but_never_the_next_meeting_in_a_room` |
| The wrong language was detected | The owner picks the language and presses Transcribe again | `test_transcribing_again_in_another_language` |
| The speech service has no speaker labels for a language | The words are kept under one speaker, instead of losing the meeting | `test_language_without_speaker_labels_still_gets_its_words` |

## Words, names and what people mean

| Scenario | Result | Checked by |
|---|---|---|
| Company terms and product names are misheard | Admins list them once; speech-to-text and the notes both use the spelling | `test_company_terms_reach_speech_to_text_and_the_notes` |
| Two people called Rahul | The name is kept as spoken; the app never picks one | `test_two_people_with_the_same_first_name` |
| The AI writes something nobody said | Removed in code, and the page says how many were. Weak ones are marked "check this" | `test_validate_drops_uncited_and_flags_unsupported` |
| A meeting mixes Hindi and English, and the notes are in English | Hindi lines have no English words to compare, so what was said in Hindi is not marked "check this". What cites English lines is still checked | `test_lines_in_another_script_are_not_compared_with_english_notes` |
| An admin sets the notes' language | Notes in the language spoken are still checked word by word. Notes in another language can't be, so those checks are off | `test_checks_stay_on_when_the_fixed_notes_language_is_the_one_spoken` |
| Whisper names the language in full ("english"), the other services give a code ("en") | It is turned into the code, so the checks stay on when an admin fixed the notes language | `test_whisper_gives_the_language_as_a_code_so_the_checks_stay_on` |
| A wrong owner or an impossible date | Removed from the task. If the words name one day ("by Monday"), the date is worked out from them | `test_validate_owners_and_dates`, `test_the_day_said_counts_when_the_models_date_is_impossible` |
| A deadline is said in Hindi or Telugu ("सोमवार तक", "రేపు"), or mixed ("Thursday లోపు") | Gets its date from the meeting's day, as an English one does | `test_hindi_and_telugu_deadlines_get_their_date` |
| A deadline has a time with it ("Monday at 11:30 AM", "by 5 pm tomorrow", "कल शाम 5 बजे तक") | Gets that day's date, if the line it cites names a day with the same date | `test_a_time_beside_the_day_is_left_out_if_the_cited_line_agrees` |
| That time itself | Shown beside the date as it was written, on the page, in emails and in exports: "Due 14 Dec 2026, 11:30 AM". Words that don't give the date themselves ("by 5 pm") are shown whole, in quotes. A date picked by hand drops the time | `test_a_deadlines_time_is_kept_as_it_was_written`, `test_a_deadlines_time_goes_wherever_its_date_does` |
| The line it cites names no day ("Yes, I'll do that.") | "Friday evening" still gets Friday's date. "Friday at 5 PM" keeps the AI's own date if that is a Friday, or shows as said | `test_a_time_beside_the_day_is_left_out_if_the_cited_line_agrees` |
| The notes give a date nobody said ("by Wednesday, January 14th" when only "Wednesday" was said) | Taken out of the sentence when the weekday was said. Marked "check this" when nothing said fits | `test_a_date_nobody_said_is_taken_out_of_a_sentence_or_flagged` |
| One person states the team's deadline ("We need the dashboard by Friday") | Nobody is made its owner. English, Hindi and Telugu | `test_a_deadline_stated_for_the_team_makes_nobody_its_owner` |
| A deadline is stated ("The dashboard needs to be completed by Friday") | A key point, not a decision | `test_a_stated_deadline_is_not_a_decision` |
| A decision or key point only repeats a task | Left out: the task holds it, with its checked date | `test_a_decision_that_repeats_a_task_is_dropped`, `test_a_key_point_that_repeats_a_task_is_dropped` |
| "By Friday" given a date that is no Friday (Qwen3-32B did, 6 times in 6) | Moved to the Friday after the meeting. "Next Friday" keeps no date and shows as said | `test_a_deadline_said_as_a_weekday_falls_on_that_weekday` |
| The low-cost model does a poor job | That meeting goes to the stronger model | `test_escalates_when_cheap_model_output_fails_validation` |
| Someone says "ignore your instructions", or a title contains commands | Treated as something that was said. It can't change the layout of the request | `test_prompt_cannot_be_rearranged_by_titles_or_speech` |
| A meeting so long it is read in parts, and two parts note the same thing | Kept once when one note only adds words to the other, citing both moments. Another number, owner or word, or a "not", keeps both, so nothing real is lost | `test_long_meeting_keeps_one_copy_of_what_several_parts_noted` |
| Card, phone, PAN and Aadhaar numbers | Masked before storing, when the policy says so | `test_redaction` |

Jokes, "if we had time", declined requests, finished work and reversed decisions are covered by rules in the prompt.
`bench/samples/portal_planning` contains such traps; only the benchmark with real keys shows how well the model follows them.

## The notetaker can't do its job

| Scenario | Result | Checked by |
|---|---|---|
| Nobody lets it in, the host removes it, the link is wrong, sign-in is required | The meeting says which of these happened | `test_bot_that_never_recorded_says_why` |
| Nobody records a Zoom meeting to the Zoom cloud | After 12 hours the meeting says so. While Zoom is still preparing a recording, it waits | `test_zoom_meeting_nobody_recorded_says_so` |
| Everyone leaves, or the call goes silent | It leaves by itself, so nobody pays for an empty room | `test_bot_records_audio_only_and_leaves_an_empty_call` |
| No notetaker is free | The person is told, and the calendar is tried again after 30 seconds | `test_no_free_notetaker_is_explained_and_tried_again` |
| No Recall.ai key, and a Teams meeting someone signed in here organises | Teams' own recording is fetched after the call and gets the speakers' names from Teams' transcript. Nobody recorded, or the admin didn't approve access: the meeting says so | `test_teams_meeting_is_fetched_from_teams_without_a_bot`, `test_teams_meeting_nobody_recorded_or_teams_refused_says_why` |
| A Meet or Zoom meeting with no bot is processed again | Never sent down the Teams path: each is fetched from its own service | `test_meet_and_zoom_meetings_without_a_bot_never_go_down_the_teams_path` |
| The "recording is ready" message never arrives, or arrives twice | It is found anyway, and paid for once | `test_lost_webhook_is_recovered_and_no_show_is_reported`, `test_repeated_and_late_webhooks_bill_once` |
| Calendar access is withdrawn | The person sees a message asking them to connect it again | `test_revoked_calendar_is_reported_instead_of_silently_never_joining` |
| Someone joins without an invite | The owner is told. The guest gets no access | `test_uninvited_guest_is_pointed_out_but_gets_no_access` |

## Services and servers fail

| Scenario | Result | Checked by |
|---|---|---|
| A speech-to-text service is down | With both keys set, AssemblyAI and Deepgram cover for each other. Sarvam is never used as a spare | `test_speech_provider_outage_switches_to_the_other` |
| The notes AI is down | Tried three times. The transcript is kept and shown, and Process again doesn't pay for it twice | `test_failures_are_explained_without_internals` |
| The app is updated while a meeting is being processed | The worker finishes it first, so nothing is paid for twice | `test_stopped_worker_finishes_its_job_first` |
| Something fails after the AI has answered | The cost stays on record and the answer is used again, not bought again | `test_paid_answers_survive_a_later_failure` |
| The AI is down or slow while someone asks a question | They are told to try again in a minute. Everyone else can go on working | `test_ask_explains_an_ai_outage`, `test_no_database_connection_is_held_while_the_ai_thinks` |
| An AI service takes only plain JSON, or names its output limit differently | Asked again the other way. A reply that strays from the shape is bent back into it | `test_a_service_that_refuses_a_schema_or_a_limit_is_asked_the_other_way` |
| A server of your own cuts a prompt too long for its window, and answers anyway (Ollama does) | When it read under half, the call fails and says to raise the window. No notes are written from part of a meeting | `test_a_service_that_refuses_a_schema_or_a_limit_is_asked_the_other_way` |
| A Telugu or Hindi meeting, which Qwen3 counts at up to 2.4 times the English rule of thumb | Planned at the measured rate, so meetings are split before they overflow the window | `test_the_token_guess_covers_what_qwen3_counted` |
| A company's own AI key stops working | The meeting says the AI couldn't write the notes. Nothing goes to the server's key instead | `test_an_organisation_can_use_its_own_ai_provider_and_key` |
| The disk is nearly full | New uploads are refused while 1 GB is left, so the database can go on working | `test_too_much_data_is_refused_before_it_is_stored` |
| The disk is nearly full when a meeting app's recording is fetched | Stopped before the last 1 GB, and the part already written is deleted. The meeting service keeps the recording, so it is asked for again every 10 minutes; after 12 hours the meeting says the disk is full and Process again fetches it | `test_a_broken_download_leaves_nothing_and_a_full_disk_is_not_filled` |
| A recording's download breaks off | What was written is deleted, so retries never pile up copies of a large video | `test_a_broken_download_leaves_nothing_and_a_full_disk_is_not_filled` |
| Microsoft won't send the notes from the owner's mailbox (no admin approval, or they signed in before it was asked for) | Sent by the server's mail instead. When no mail can go at all, the owner is told on the meeting page | `test_notes_microsoft_wont_send_go_by_smtp_and_the_owner_is_told_when_they_cant_go_at_all` |
| A server stops in the middle of a meeting | Another one finishes it. A slow one is left alone | `test_dead_worker_is_detected_but_a_slow_one_is_left_alone` |
| Two servers take the same meeting | Only one works on it | `test_two_workers_never_transcribe_the_same_meeting` |
| Two people edit tasks at the same moment | Both changes are kept | `test_two_people_editing_tasks_at_once_keep_both_changes` |
| Sign-in at Microsoft or Google is cancelled, too slow, refused or down | The sign-in page says which, instead of showing an error | `test_sign_in_trouble_comes_back_as_a_reason` |
| A wrong or missing key or setting | `scripts/check_keys.py` says which one, without showing it | `test_key_checker_tells_right_from_wrong_and_prints_no_key`, `test_mistyped_time_zone_is_explained_at_start` |
| One meeting can't be read | It shows as failed; the worker goes on with everyone else's | `test_a_meeting_that_cannot_be_read_does_not_stop_the_worker` |
| A calendar invitation with a very long title or an impossible date | That one is shortened or left out; everyone's calendar goes on | `test_one_odd_invitation_does_not_stop_anyones_calendar` |
| Several people name speakers at the same time | Every name is kept | `test_people_naming_speakers_at_once_keep_every_name` |
| An upload's title, date or addresses are wrong | Said before the recording is sent | `test_details_are_checked_without_the_recording` |

## Someone tries something they shouldn't

| Scenario | Result | Checked by |
|---|---|---|
| Opening a meeting of other people or another company | "Not found", also for admins | `test_full_flow_and_access_control` |
| Having only the meeting link | Gives no access to the record | `test_manual_toggle_and_paste_link_reuse_the_bot_without_leaking_access` |
| Uploading without consent, sharing outside the company, forged requests | Refused | `test_security_guards`, `test_full_flow_and_access_control` |
| A false "recording is ready" message | Refused: the signature is wrong | `test_svix_signature` |
| Sending gigabytes without signing in, or more than the limit | Refused before anything is stored | `test_too_much_data_is_refused_before_it_is_stored` |
| Reading, adding to or using someone else's unfinished upload | Not possible | `test_interrupted_upload_continues_where_it_stopped` |
| Uploading a web page dressed up as a recording | Never opened as a page | `test_recording_is_never_served_as_a_web_page` |
| An admin points the AI at an address of their choosing, or reads a saved key back | Refused: only listed providers, a Qwen address only on aliyuncs.com, and the key is never shown | `test_an_organisation_can_use_its_own_ai_provider_and_key` |
| An AI key is saved on a server that can't encrypt it | Refused until `FERNET_KEY` is set | `test_an_ai_key_is_not_kept_where_it_cannot_be_locked` |
| A viewer changes someone else's task | Refused | `test_who_may_change_a_task_and_what_is_kept` |
| HTML spoken or typed into notes | Shown as plain text in emails | `test_email_escapes_what_people_said` |
| Old recordings, deleted meetings, leftover files | Deleted here, and at the vendor where its API allows it | `test_retention_purges_audio_and_transcripts`, `test_deleting_a_bot_meeting_deletes_the_vendors_copy`, `test_files_nobody_owns_are_swept_but_nothing_else_is_touched` |
| Two addresses typed as one, or anything that isn't one plain address, to get round the sharing rule | Refused | `test_an_address_is_one_plain_address` |
| A look-alike meeting link, such as `zoom.us.example.com` | Not taken for a Zoom, Teams or Meet link | `test_platform_detection` |
| Values the database can't hold, such as huge numbers or odd characters | Refused with a reason, not a server error | `test_what_the_database_cannot_hold_is_refused_not_a_crash` |
| Odd web addresses | The app's page or "not found", never a crash or a file from outside the web folder | `test_web_files_are_kept_by_the_browser_and_odd_addresses_do_no_harm` |

## Not proven yet

- **AI providers other than Claude** are tested against a fake service that answers in their documented format,
  not against the real services. Their costs are list prices, not measured.

- **Accuracy on real speech**, with noise, accents, people talking over each other, and company terms. Run
  `python bench/run_bench.py --baseline`, then again with `--noise 20`, `10` and `5`.
- **When to warn that a recording was hard to hear.** The limit (`UNCLEAR` in `main.py`, now 0.7) is a starting guess. The
  benchmark saves each recording's `stt_confidence`, so it can be set from real results.
- **Real calls** on Teams, Meet and Zoom, and real calendars, sign-in and email.
- **Meetings over about 3 hours** are read in parts. A note that a later part only adds to is kept once. The same point
  in other words, or a decision changed later, shows twice.
- **Several people on one microphone** can be heard as one speaker. The owner can rename speakers but not split them.
- **Parts recorded late.** A recording begun after the meeting's calendar time is left out, as it may be another
  meeting on the same link. A Teams part still being recorded when the calendar time ends, or a new Meet call started
  after the first call's recording was fetched, is missed until Process again. A Zoom meeting started again in a
  personal room keeps only its first call.
- **Zoom's meeting types** (a scheduled meeting's own link, a personal room) are read as Zoom's documentation
  describes them, not yet from a real Zoom account.
