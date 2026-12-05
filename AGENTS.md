# Working on VHS Studio

## Ponytail is required for development

- Use the Ponytail skill for every development task: implementation, fixes,
  refactoring, reviews, tests and dependency decisions. This applies to the main
  agent and every delegated agent. Read the available skill before starting.
- Choose the smallest complete solution, reuse existing code and dependencies,
  and avoid speculative features or abstractions. Keep validation, data safety,
  accessibility and meaningful checks intact.
- Include this requirement in delegated development tasks. If the skill is not
  available, state that limitation instead of claiming it was used.

## Usability is part of completion

- Design for a family member digitising a VHS tape, not a video engineer. Explain
  the purpose, the next step and where the result is saved before technical detail.
  Explain who uses the result, how to reopen/use it, and whether it changes the
  video, stores a separate file or feeds another feature. A field list is not a
  purpose statement. Label plain-text time lists honestly; do not imply playable
  chapters or automatic seeking.
- Use familiar, specific labels. An internal name such as "tape card" or
  "century rule" is not a sufficient user-facing explanation. Show an example.
- Prefer a short inline explanation for essential meaning; tooltips and optional
  first-use guidance provide extra detail. Important instructions must not depend
  on hovering. Guidance must be dismissible, remembered, disableable and replayable.
- Keep the main flow small. Put specialised controls next to their task, and keep
  advanced settings optional. Adding another feature is not permission to crowd
  the main window or introduce another unexplained term.
- Supply English and German text together. Preserve configuration, drafts, queue
  selection and widget layout when changing language.
- Check keyboard access, visible checkbox states, contrast, text wrapping and
  resizing. Verify the main window at 980×620 and supporting dialogs at their
  minimum size. Correct rendering must not depend on installing a font.
- For UI changes, review the actual behaviour and obtain an independent usability
  review when agents are authorised. Respect the user's limit on concurrent agents.
  Run meaningful regression checks; do not claim screenshot inspection if tools
  did not permit it. Do not treat a tutorial as a substitute for clear controls.

## Public README

- Write for someone visiting the GitHub project for the first time. Start with
  what VHS Studio helps them do and one direct Windows download link. Place the
  app screenshot immediately below that introduction, followed by a short list
  of distinct things they can do with the app.
- Guide readers through one safe first run with the actual button labels, a
  test recording and a separate export destination. Briefly explain what
  happens to source recordings, where results can be found, and how to select a
  language or reopen an autostart job.
- Document public defaults and verify paths against a fresh archive.
  Keep compatibility details for an individual installation in local notes.
- Keep detailed settings, codec and hardware comparisons, troubleshooting,
  builds and automation in the app help or linked documentation. Keep help,
  privacy and license information easy to find at the end.
- Verify the download link, relative links, UI labels, supported platforms and
  languages against the project. Use a screenshot with sample data and
  refresh it when visible controls or layout change. Have two agents review
  substantial README revisions independently when agents are available.

## Data and working practices

- Preserve original video and raw OCR evidence. A camera stamp, a corrected OCR
  reading and an estimated event date are different kinds of information.
- Keep profiles and scan caches compatible; never label a different image region
  as already scanned because an older profile finished.
- Do not put personal paths, credentials, footage, diagnostics or generated media
  in public source files. Keep coordination notes and test results outside the
  public source distribution.
- Clean up temporary previews, test renders, extracted frames and abandoned work
  after testing. Retain only necessary source files and explicitly wanted outputs.
- Respect current user constraints on offline work, publication and file access.
  Do not push, publish, access network shares or download components when forbidden.
- Coordinate ownership before editing another agent's files. Report concrete
  fixes, validation and remaining limitations. Do not change the original family
  archive's startup scripts as part of GUI work.
