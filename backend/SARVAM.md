# Sarvam tools

Set `SARVAM_API_KEY` in the backend environment or in the ignored repository root
`.env` file. Set the variable in your hosting provider's secret settings for deployment.
The frontend never receives the key.

Open the assistant in the workspace and select a case. The investigator brief
shows existing findings without contacting Sarvam. Generating suggestions, chatting,
drafting a report and using the tools can consume credits.

Sarvam tools provide the following actions.

* Documents sends a verified original PDF of up to five pages for parsing or
  extraction of a title, dates and references. Results are previews. Original
  evidence is unchanged.
* Audio submits a recording for transcription with speaker labels and timestamps.
  Recordings can also be captured in the browser. Speaker labels do not establish
  identity. Use the transcript in chat or copy it for review.
* Search sends a query and up to 40 excerpts from a shortlist of up to 500 case
  records for semantic ranking. Results cover only that shortlist.
* Language translates text and reads it aloud. A chat reply can be opened here
  using the Read or translate reply button.

After submitting a document or audio job, select Check job to retrieve its result.
Job tickets expire after two hours and are bound to the submitting workspace user.
Keep the tools panel open while checking a job. Processing results are not saved
to the evidence vault automatically.

The backend counts attempted paid requests against a shared daily limit of 30
and a per user limit of 10. Set `SARVAM_DAILY_REQUEST_LIMIT` and
`SARVAM_USER_DAILY_REQUEST_LIMIT` to change those limits. The limits count
requests, including failed attempts. They do not guarantee a rupee budget because
provider charges depend on the operation and input size.

Provider results and suggested explanations require investigator review.
