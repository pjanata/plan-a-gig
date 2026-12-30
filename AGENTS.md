# Agent guide

## Local environment

- The project-root `.env` contains local secrets and is gitignored. Never
  print it, include its contents in chat or logs, or commit it. Environment
  variables override it; tests should use synthetic values.

## Google service-account credentials

- The local service-account JSON file is
  `config/local/plan-a-gig-google-service-account.json`. The `local/` rule in
  `.gitignore` ignores this directory. Never commit or force-add the file.
- Treat the entire file and all values derived from it as secrets. Do not
  display, print, copy into chat, log, upload, or include them in test output.
  Do not ask the user to paste credentials. Never open or search the file for
  exploratory inspection.
- `GOOGLE_SERVICE_ACCOUNT_KEY_FILE` in `config/settings.py` specifies the
  local path. `config.google_credentials.load_drive_credentials()` reads it
  only when requested, using Google's authentication library. Keep credential
  values out of Django settings, templates, logs, exceptions, and responses.
- Use synthetic credentials in tests. Report sanitized errors only; do not
  expose underlying parsing exceptions or traceback locals containing secrets.
  Django debug pages can display local variables, so never expose debug mode
  publicly or use it to inspect real credentials.
- Do not assume the credential file exists or call the Google Drive API
  without the required access and task.

## AWS integration
Set up Agent Toolkit for AWS by following instructions:
https://docs.aws.amazon.com/agent-toolkit/latest/setup.md

Your AWS Region is: us-east-2
AWS experience: The new AWS experience