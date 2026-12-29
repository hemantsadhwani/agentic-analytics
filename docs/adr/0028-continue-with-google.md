# 28. Who may sign in with Google, and what do we keep about them?

**In one line:** Anyone with a Google account may sign in and try their own chat and reports;
they get no role, and other people see only their first name.

| Question | Answer |
|---|---|
| Who may sign in with Google? | Anyone with a Google account, in dev and prod |
| What role do they get? | None. They may chat, keep memory and start report runs (daily caps as before) |
| Who can publish a report? | Only an approver. An admin adds each approver by hand, after their first sign-in |
| Do the test accounts still work? | Yes, username and password, as before. Since 22 Dec 2026 the page shows "Sign in with a test account" only at `?test-account` (or when Google is not set up): visitors see Google alone; the owner keeps a second person for the four-eyes demo |
| What do other people see? | The first name (`given_name`), or "Google user". Never the e-mail |
| What does it cost? | $0 up to 10,000 monthly active users on the Lite plan (Google is a social provider) |
| What if Google is not set up? | Both settings empty: no Google button, and Terraform's plan is exactly as before |

## The problem
Sign-in needed an admin to make every account (ADR-0025). A recruiter who wants to try the
product cannot wait for that. But publishing a report must stay with a few trusted people,
and the page shows names to other users ("Started by"), so it must not leak e-mail addresses.

## What we chose

```mermaid
flowchart LR
    A[Continue with Google] --> B[Cognito: identity_provider=Google]
    B --> C[Google account chooser]
    C --> B
    B --> D[Page: code + PKCE, access token]
    D --> E[API Gateway checks the token]
    E --> F[Lambda: first name from Cognito userInfo, cached]
```

- **Google in the same user pool.** One Terraform resource, `aws_cognito_identity_provider`
  "Google". Cognito makes the user at the first sign-in, named `google_<Google's id>`.
- **No role from Google.** Roles still come only from the `approver` group, set by an admin.
- **No pre sign-up Lambda.** Self sign-up stays off; AWS says federated users are still made
  at their first sign-in (source below). So nobody can sign up with a password.
- **A friendly name, safely.** The Lambda sends the user's own access token to Cognito's
  `/oauth2/userInfo`, keeps only `given_name` (30 days, in the user's own state), and drops
  the e-mail. It needs no IAM right. We never trust an ID token the browser sends.
- **CI must have both secrets.** A missing GitHub secret stops the deploy by name before
  the plan; it can never quietly delete Google sign-in.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Read the name with `cognito-idp:AdminGetUser` | The permissions boundary has no `cognito-idp` action, and userInfo needs no IAM right at all |
| Read the name from the ID token the browser sends | The browser could make one up; only a server-checked token counts |
| Add the name to the access token (pre token generation trigger) | Changing access tokens needs the Essentials plan; we are on Lite |
| A pre sign-up Lambda that allows only Google | Not needed: self sign-up is off, and AWS still lets federated users in |
| Google as a generic OIDC provider | OIDC users have their own price after 50 a month; the "Google" type counts like a password user |
| Map `email_verified` | E-mail is a sign-in alias here; a verified copy of a test user's address would take that alias away from the test user |

## What it cannot do yet
- Checked on prod with a real Google account on 6 Dec 2026: the first sign-in created a `google_...` user (status `EXTERNAL_PROVIDER`) in the prod user pool.
- A Google user who changes their first name is shown the old one for up to 30 days.
- The button text uses Arial or Roboto: Google Sans is not loaded (no third-party fonts).

## Try it
```
pytest -q tests/api/test_web_api.py -k "google or email or first_name or test_users"
terraform -chdir=infra/modules/app test        # Google off = as before; on = provider + both IdPs
```
Set up and apply: `docs/runbooks/dev_deploy.md`, part E, steps 43 to 48.

## In short
> Anyone can sign in with Google through the same Cognito user pool, but signing in gives no
> role: approvers are a Cognito group an admin manages. Other users see a first name only.
> The Lambda reads it from Cognito's userInfo endpoint with the caller's own access token,
> so it needs no extra IAM permission, and the e-mail is never stored or shown.

## New words
| Word | Meaning |
|---|---|
| identity provider (IdP) | Another service that proves who you are, here Google |
| federated user | A user who signs in through an identity provider, not with our password |
| social provider | Cognito's name for Google, Facebook, Apple and Amazon sign-in |
| userInfo endpoint | A Cognito address that returns your own profile when you show your access token |
| OAuth client | Google's record of our app: an id, a secret, and the addresses it may return to |
| redirect URI | The address Google sends the browser back to after sign-in |
| monthly active user (MAU) | One person who signs in at least once in a month; Cognito prices by it |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

### Terraform (`infra/modules/app/auth.tf`, `web.tf`, `variables_web.tf`, `outputs_web.tf`)
| Setting | Google off (default) | Google on |
|---|---|---|
| `google_client_id`, `google_client_secret` | `""` | both set; one without the other fails validation |
| `aws_cognito_identity_provider.google` | none | type `Google`, `authorize_scopes = "openid email profile"` |
| Attribute mapping | - | `email`, `given_name`, `name`, `username = sub` (not `email_verified`) |
| App client `supported_identity_providers` | `["COGNITO"]` | `["COGNITO", "Google"]`, with `depends_on` the provider |
| App client scopes, `config.json` scope | `openid email` | `openid email profile` |
| `config.json` | as before | adds `"google": true` (the page then shows the button) |
| Chat Lambda environment | as before | adds `AUTH_USERINFO_URL = https://<sign-in domain>/oauth2/userInfo` |
| Output `google_redirect_uri` | `https://<sign-in domain>/oauth2/idpresponse` (known before Google is on) | the same |
| Output `google_sign_in_url` | `""` | the authorize address with `identity_provider=Google` (a check; sign in from the page, which adds PKCE) |

- `lifecycle.ignore_changes` on the six Google addresses Cognito may fill in
  (`authorize_url`, `token_url`, ...), so they do not show as a change on every plan. Not seen
  on AWS yet.
- The client secret is in the Terraform state (S3, encrypted) and in plan files on the CI
  runner; it is never printed (the variable is `sensitive`).
- Values: `infra/envs/<env>/google.auto.tfvars` (git-ignored), written by
  `infra/google_tfvars.py` from Google's client file `infra/build/google_client.json`
  (git-ignored; the script prints only "wrote <path>"), or
  `TF_VAR_google_client_id` / `TF_VAR_google_client_secret` from the GitHub secrets
  `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` in `deploy.yml` (dev) and `promote.yml` (prod).
  One Google client serves both environments.
- If a secret is missing, the step "Check the Google sign-in secrets are set" fails with
  `Missing GitHub secret(s): GOOGLE_CLIENT_SECRET` before any plan. If a plan would still
  delete the provider (for example, promoting a release older than this change), the plan
  guard stops it (ADR-0026).

### Who you are (`identity.py`, `names.py`, `web_api.handle`)
- `user_id` = the token's `sub`, as for every user. Roles = known `cognito:groups` only.
- `is_google(claims)`: the `username` claim starts with `google_` (any case). Cognito names a
  federated user `<provider>_<id>`, lower case in a case-insensitive pool (attribute-mapping
  page below).
- Such a user is first named "Google user". `names.with_first_name` then:
  1. reads `profile#display_name` under owner `u:<sub>`; if found, uses it;
  2. else calls `GET <AUTH_USERINFO_URL>` with `Authorization: Bearer <the request's token>`
     (3 s timeout); keeps `given_name` only: control characters removed, spaces collapsed,
     at most 40 characters, refused if it contains `@`; stores `{"name": ...}` for 30 days;
  3. on any error: "Google user", nothing stored, tried again on the next request.
- `web_api.py` lines changed: the `names` import; `Web(userinfo=...)`; three lines in
  `handle` (read `claims` once; `if is_google(claims): user = with_first_name(...)`);
  `web_from_env` passes `userinfo_from_env()`.
- The page shows "Signed in as a Google user" at once, then the first name from
  `GET /api/reports` (`you.name`).

### Privacy line on the page, and the privacy page
(Now `web/public/privacy.html`, the same file. The code was removed on 29 Dec 2026; the last commit that held it is fbe6688.)
`infra/site/privacy.html` (linked from the footer; Google's consent screen points to it) says
what is kept, where, and how to delete it.
"Sign in with Google to try your own chat and reports. We keep your first name, not your
e-mail, on shared pages." True because: report rows store `started_by_name` /
`decided_by_name` = the first name; audit rows store the `sub`; logs carry the `sub`. The
e-mail is kept only in the Cognito user pool, where an admin uses it to find a person
(runbook step 47).

### Sign-up and the pre sign-up trigger
`allow_admin_create_user_only = true` blocks the `SignUp` API (username and password). It
does not block Google: "If you do not enable self-registration, new users must be created by
administrative API actions using IAM API credentials or by sign-in with federated providers."
So no pre sign-up Lambda was built.

### Cost
| Item | Price | Our use | Cost |
|---|---|---|---|
| Cognito Lite, password and social users | first 10,000 MAU a month free (per account) | a few people | $0 |
| SAML / OIDC federation (not used) | 50 MAU free, then $0.015 each | none: "Google" is a social type | $0 |
| userInfo call | no charge listed | once per person per 30 days | $0 |
| Google OAuth client | free | one client | $0 |

### Tests
- `tests/api/test_web_api.py`: a Google user gets `sub` as id, "Google user", no role, and the
  approver role only from the group; the first name from userInfo; the cache (one lookup for
  three requests, only `{"name"}` stored); another user's runs list holds no e-mail and no `@`,
  even when Google's `given_name` is an e-mail; a failed lookup is not cached; Google off or no
  token gives "Google user"; test users unchanged and never looked up.
- `tests/infra/test_deploy_pipeline.py`: both workflows check the two secrets before the plan and
  pass them as `TF_VAR_*`; `google_tfvars.py` writes both files and prints no value, refuses a
  wrong file without echoing it; both tfvars files and the client file are git-ignored.
- `infra/modules/app/tests/deploy.tftest.hcl`: off = no provider, `["COGNITO"]`, scopes and
  `config.json` as before; on = one provider, `["COGNITO", "Google"]`, `profile`, the userInfo
  setting; an id without a secret is refused.

### Sources (checked 5 Dec 2026)
- Federated users with self sign-up off: docs.aws.amazon.com/cognito/latest/developerguide/how-to-create-user-accounts.html
- Social providers on Lite, classic hosted UI on every plan, access-token changes need Essentials: docs.aws.amazon.com/cognito/latest/developerguide/cognito-sign-in-feature-plans.html
- Pricing, 10,000 MAU free for direct and social sign-in on Lite: aws.amazon.com/cognito/pricing
- `identity_provider=Google` "bypass[es] managed login": docs.aws.amazon.com/cognito/latest/developerguide/authorization-endpoint.html
- userInfo with an access token, `openid profile` returns `given_name`: docs.aws.amazon.com/cognito/latest/developerguide/userinfo-endpoint.html
- Federated usernames, lower case in case-insensitive pools: docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pools-specifying-attribute-mapping.html
- A verified alias moves to the last user who verified it: docs.aws.amazon.com/cognito/latest/developerguide/user-pool-settings-attributes.html
- Google console steps, `/oauth2/idpresponse`, the 100-user cap of unverified apps: docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pools-social-idp-google.html
- Audience, External, "Publish app": support.google.com/cloud/answer/15549945
- Button rules (text, unchanged "G", light #FFFFFF / #747775 / #1F1F1F, dark #131314 / #8E918F / #E3E3E3, 12-10-12 px padding, 14/20 medium): developers.google.com/identity/branding-guidelines

</details>
