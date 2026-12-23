# Optional GitHub issue reader

[Connected accounts · #18](BUILD.md#issue-18) · [App boundaries](APPS.md#provider-constraints) · [Reader](../github_reader.py) · [Synthetic tests](../tests/test_github_reader.py)

**Status** · This optional online PC feature is off by default. The offline runtime does not stage its service, worker or dialog. Browser controls and service responses were tested with synthetic data. Windows also ran an isolated interpreter with a mocked provider and protected a random value using the signed-in Windows account. Live authorization and GitHub issue retrieval have not been tested.

The only supported read lists recent open and closed issues from one selected repository. The reader omits pull requests, bodies, comments, labels and author data. It cannot create issues, post messages, push code, change permissions or open links.

## Configure a separate online session

1. Use a dedicated [GitHub App registration](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/registering-a-github-app). Enable device flow and expiring user access tokens. Disable webhooks. Give the app only read access to repository **Issues** and **Metadata**. Leave account and organization permissions empty. Review [GitHub App permissions](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/choosing-permissions-for-a-github-app).
2. Install the app for one selected repository. Record its exact owner/name and numeric repository ID. Supply the app’s public client ID and numeric app ID to the online service. The reader accepts no client secret, personal access token, app private key or host override.
3. If you choose to test the connection, close Relay first. Use a fresh PowerShell window in the regular Windows checkout. Set the three variables for that window only. Replace both example values with the public IDs of your dedicated app. Keep the offline profile unchanged.

```powershell
$env:RELAY_ENABLE_GITHUB = '1'
$env:RELAY_GITHUB_APP_ID = '<numeric app ID>'
$env:RELAY_GITHUB_CLIENT_ID = '<public client ID>'
& '.\Start with Qwen.cmd'
```

4. From Personal on the PC, choose **Settings → GitHub issues**. Check the app ID, repository and numeric repository ID before starting sign-in. Follow the fixed GitHub device link and review the grant. Never send a code to another person. Check sign-in from the same dialog. Select **Read recent issues** when you want the list. Opening Settings does not contact GitHub.
5. Close the dialog to discard the visible results or choose **Disconnect** to end the local connection. The helper expires automatically. A project switch, logout or shutdown also closes it. To disable the feature, stop this instance, close the PowerShell window and launch normally. See the separate revocation step below.

The PC host checks the current actor, project, session expiry and mode before each authorized call. A hidden child interpreter receives commands over anonymous pipes, with a limited environment and a 40-second watchdog. It runs under the Windows user account without an OS sandbox. The short sign-in code is shown only on the first authenticated begin response. Device and access tokens remain in the helper. Keep HTTP logging and request capture disabled.

## Service calls

The signed-in host calls `GitHubService.dispatch(session, data)` for one explicit operation at a time. The data object contains `op` and just the fields shown below. The returned connection ID identifies the current service session. The host still authenticates every call.

| Operation | Additional fields | Result |
| --- | --- | --- |
| `status` | None | Disabled, disconnected, pending or connected. Reports local state without contacting GitHub. |
| `begin` | `repository` as owner/name, `repositoryId` as a positive integer, `requestId` as 32 fresh lowercase hex characters | Pending connection ID, local expiry and minimum polling delay. A repeat of the same active request reuses the connection. |
| `poll` | `id` | Wait at least `retryAfter` seconds between polls. Stop on failure, expiry or success. A connected result includes the verified account login. |
| `issues` | `id` | Rechecks access before and after reading, then returns up to 12 issue summaries with `number`, `title`, `state` and `updated`. Render titles as untrusted plain text. |
| `clear` | `id` | Forgets the last successful issue-read time. Clear any displayed results in the host as well. |
| `disconnect` | `id` | Drops the local credential reference, pending sign-in, identity and activity. Rejects late results and stops subsequent page requests. |

The only outbound destinations are the two GitHub sign-in endpoints on `github.com` and selected read endpoints on `api.github.com`. GitHub receives the public client ID, assigned device code, repository identifier, normal authentication headers, API queries and connection metadata. The service sends no project files, prompts, notes or other Relay data. It does not follow redirects or URLs from response headers or issue text.

GitHub can ignore a requested repository restriction during [device sign-in](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app#using-the-device-flow-to-generate-a-user-access-token). The reader therefore checks the [authenticated user](https://docs.github.com/en/rest/users/users#get-the-authenticated-user), [accessible app installations and repositories](https://docs.github.com/en/rest/apps/installations), app permissions, suspension, owner/name and repository ID. It requires exactly one visible installation with selected-repository access and one matching visible repository. These endpoints describe access visible to this user. Check the installation itself to confirm its full scope.

The reader requests [repository issues](https://docs.github.com/en/rest/issues/issues#list-repository-issues) in descending update order. It constructs at most three numbered [pages](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api) of eight records each and deduplicates by issue number. A full final page can set `truncated` even if there are no further results. A busy repository can change between pages. Titles are limited to 256 characters. The reader has no persistent issue cache or index.

## Expiry and recovery

The reader accepts device codes lasting up to 15 minutes and expiring user access tokens lasting up to eight hours, capped by the PC sign-in. Early polls make no HTTP request. A slowdown increases the delay. The service discards refresh tokens. It checks both elapsed and wall time before use and drops expired handles on the next operation. Restart requires fresh authorization.

Only opaque references to [Windows user-protected data](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) stay in the service session. The protected bytes live in process memory. The service [unprotects them](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptunprotectdata) for the request. Plaintext necessarily exists briefly in application and TLS buffers. The reader clears native buffers it controls. Python cannot guarantee erasure of every temporary copy.

Failed provider checks, unexpected data and timeouts end the local connection. Requests use an eight-second socket timeout and discard results beyond a 35-second operation budget. DNS or a stalled transport may take longer to return. Disconnect cannot recall a request already sent. If a sign-in result is uncertain, inspect the account before trying again. To remove GitHub-side authorization, use [GitHub’s revocation controls](https://docs.github.com/en/apps/using-github-apps/reviewing-and-revoking-authorization-of-github-apps). Local disconnect alone leaves the provider grant in place.

## Verify and roll back

Run the isolated tests with the existing environment. No new packages are required.

```powershell
.\.venv\Scripts\python.exe -E -s -B -m unittest tests.test_github_reader tests.test_github_service tests.test_github_routes -v
node --test test_github_issues.js
```

Before a live release, check consent, expiry, revocation and disconnect with a dedicated test account. Repeat the [disconnected trial](DISCONNECTED.md) and verify the optional service is absent. To roll back, disconnect, close the service, clear host displays and remove its launch configuration. Revoke the GitHub authorization and uninstall the dedicated app if no longer needed. No Relay database migration is involved.
