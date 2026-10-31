# 3. HTTP API — route index

Every route the server exposes, generated from `app/main.py` at commit `f56496f` (134 routes), plus the routes added on 2026-10-31 (marked *new*, no line number). **Auth**: `none` = anonymous; `logged in` = any session; `member` = scope member of any role, guests included (an *open* scope, with no members, admits everyone as admin); `editor+` = editor or admin; `admin` = scope admin. Item-, folder-, attachment- and highlight-level rules (owner, assignee, folder ACL, uploader, author) come on top — see the detail documents and [01-business-rules.md §2](01-business-rules.md#2-permission-matrix).

Note bases (`/api/knowledge-bases/{slug}/…`) mirror the project content routes one for one; the differences are listed in [3b §11](03b-api-content.md#11-project-vs-note-base-differences-exhaustive).

Cross-cutting contracts (error envelope `{detail}`, 422 for validation, **423** `{locked, slug, detail}` for a locked encrypted project, 200 rather than 201 on create, session cookie) are in [3a §0](03a-api-identity-and-admin.md#0-cross-cutting-conventions) and [3b §0](03b-api-content.md#0-conventions-common-to-every-content-route).

| Method | Path | Auth | Detail | `main.py` |
|---|---|---|---|---|
| GET | `/api/users` | none | [3a](03a-api-identity-and-admin.md) | 1911 |
| GET | `/api/people` | logged in | [3a §1.2b](03a-api-identity-and-admin.md#12b-people-and-names--changes-of-2026-10-31) | *new* |
| GET | `/api/directory` | logged in | [3a](03a-api-identity-and-admin.md) | 1924 |
| GET | `/api/auth/config` | none | [3a](03a-api-identity-and-admin.md) | 1954 |
| GET | `/api/session` | none | [3a](03a-api-identity-and-admin.md) | 1968 |
| POST | `/api/login` | none | [3a](03a-api-identity-and-admin.md) | 1973 |
| POST | `/api/logout` | none | [3a](03a-api-identity-and-admin.md) | 1981 |
| GET | `/auth/oidc/login` | none | [3a](03a-api-identity-and-admin.md) | 1987 |
| GET | `/auth/oidc/callback` | none | [3a](03a-api-identity-and-admin.md) | 1995 |
| PUT | `/api/users/me/profile` | logged in | [3a](03a-api-identity-and-admin.md) | 2025 |
| POST | `/api/internal/profile-sync` | header X-Internal-Secret | [3a](03a-api-identity-and-admin.md) | 2050 |
| GET | `/api/templates` | none | [3a](03a-api-identity-and-admin.md) | 2067 |
| GET | `/api/templates/{item_type}/{name}` | logged in | [3a](03a-api-identity-and-admin.md) | 2072 |
| PUT | `/api/templates/{item_type}/{name}` | logged in | [3a](03a-api-identity-and-admin.md) | 2092 |
| GET | `/api/me/tasks` | logged in | [3a](03a-api-identity-and-admin.md) | 2102 |
| GET | `/api/me/to-close` | logged in | [3a](03a-api-identity-and-admin.md) | 2132 |
| GET | `/api/me/personal-project` | logged in | [3a](03a-api-identity-and-admin.md) | 2165 |
| GET | `/api/me/now` | logged in | [3a](03a-api-identity-and-admin.md) | 2254 |
| POST | `/api/me/now` | logged in | [3a](03a-api-identity-and-admin.md) | 2260 |
| PUT | `/api/me/now/order` | logged in | [3a](03a-api-identity-and-admin.md) | 2275 |
| DELETE | `/api/me/now/{project}/{task_id}` | logged in | [3a](03a-api-identity-and-admin.md) | 2281 |
| GET | `/api/me/requests` | logged in | [3a](03a-api-identity-and-admin.md) | 2350 |
| POST | `/api/projects/{slug}/items/{item_id}/status-requests` | member | [3a](03a-api-identity-and-admin.md) | 2355 |
| POST | `/api/me/requests/{request_id}/accept` | logged in | [3a](03a-api-identity-and-admin.md) | 2388 |
| POST | `/api/me/requests/{request_id}/reject` | logged in | [3a](03a-api-identity-and-admin.md) | 2415 |
| DELETE | `/api/me/requests/{request_id}` | logged in | [3a](03a-api-identity-and-admin.md) | 2424 |
| POST | `/api/projects` | logged in | [3a](03a-api-identity-and-admin.md) | 2432 |
| GET | `/api/projects` | logged in | [3a](03a-api-identity-and-admin.md) | 2444 |
| POST | `/api/knowledge-bases` | logged in | [3a](03a-api-identity-and-admin.md) | 2464 |
| GET | `/api/knowledge-bases` | logged in | [3a](03a-api-identity-and-admin.md) | 2476 |
| GET | `/api/projects/{slug}/config` | member | [3a](03a-api-identity-and-admin.md) | 2496 |
| PUT | `/api/projects/{slug}/statuses/{status}/color` | admin | [3a](03a-api-identity-and-admin.md) | 2526 |
| PUT | `/api/projects/{slug}/statuses` | admin | [3a](03a-api-identity-and-admin.md) | 2585 |
| PUT | `/api/projects/{slug}/workflow` | admin | [3a](03a-api-identity-and-admin.md) | 2594 |
| PUT | `/api/projects/{slug}/config` | admin | [3a](03a-api-identity-and-admin.md) | 2661 |
| POST | `/api/projects/{slug}/archive` | admin | [3a](03a-api-identity-and-admin.md) | 2671 |
| DELETE | `/api/projects/{slug}` | admin | [3a §5.6b](03a-api-identity-and-admin.md#56b-delete-apiprojectsslug-project_delete-_delete_project) | *new* |
| POST | `/api/projects/{slug}/members` | admin | [3a](03a-api-identity-and-admin.md) | 2682 |
| DELETE | `/api/projects/{slug}/members/{username}` | admin | [3a](03a-api-identity-and-admin.md) | 2705 |
| GET | `/api/projects/{slug}/lock-status` | member | [3a](03a-api-identity-and-admin.md) | 2721 |
| POST | `/api/projects/{slug}/encrypt` | admin | [3a](03a-api-identity-and-admin.md) | 2726 |
| POST | `/api/projects/{slug}/unlock` | member | [3a](03a-api-identity-and-admin.md) | 2746 |
| POST | `/api/projects/{slug}/lock` | admin | [3a](03a-api-identity-and-admin.md) | 2761 |
| GET | `/api/projects/{slug}/tags` | member | [3b](03b-api-content.md) | 2768 |
| GET | `/api/projects/{slug}/folders` | member | [3b](03b-api-content.md) | 2773 |
| POST | `/api/projects/{slug}/folders` | editor+ | [3b](03b-api-content.md) | 2778 |
| DELETE | `/api/projects/{slug}/folders/{folder_path:path}` | editor+ | [3b](03b-api-content.md) | 2785 |
| PUT | `/api/projects/{slug}/folders/{folder_path:path}/settings` | editor+ | [3b](03b-api-content.md) | 2792 |
| PUT | `/api/projects/{slug}/folders/{folder_path:path}/name` | editor+ | [3b](03b-api-content.md) | 2801 |
| POST | `/api/projects/{slug}/folders/{folder_path:path}/submodule` | editor+ | [3b](03b-api-content.md) | 2808 |
| GET | `/api/projects/{slug}/attachments` | member | [3b](03b-api-content.md) | 2813 |
| GET | `/api/projects/{slug}/submodule-files` | member | [3b](03b-api-content.md) | 2822 |
| GET | `/api/projects/{slug}/submodule-file` | member | [3b](03b-api-content.md) | 2827 |
| PUT | `/api/projects/{slug}/submodule-file` | editor+ | [3b](03b-api-content.md) | 2832 |
| POST | `/api/projects/{slug}/submodule-entries` | editor+ | [3b](03b-api-content.md) | 2837 |
| DELETE | `/api/projects/{slug}/submodule-entries` | editor+ | [3b](03b-api-content.md) | 2842 |
| POST | `/api/projects/{slug}/submodule-entries/move` | editor+ | [3b](03b-api-content.md) | 2847 |
| GET | `/api/projects/{slug}/submodule-history` | member | [3b](03b-api-content.md) | 2852 |
| POST | `/api/projects/{slug}/submodule-history/restore` | editor+ | [3b](03b-api-content.md) | 2857 |
| POST | `/api/projects/{slug}/submodule-upload` | editor+ | [3b](03b-api-content.md) | 2862 |
| POST | `/api/projects/{slug}/attachments` | editor+ | [3b](03b-api-content.md) | 2867 |
| GET | `/api/projects/{slug}/attachments/{filename}` | member | [3b](03b-api-content.md) | 2876 |
| GET | `/api/projects/{slug}/attachments/{filename}/reading` | member | [3b](03b-api-content.md) | 2883 |
| POST | `/api/projects/{slug}/attachments/{filename}/reading` | editor+ | [3b](03b-api-content.md) | 2888 |
| POST | `/api/projects/{slug}/attachments/{filename}/reading/lookup` | editor+ | [3b](03b-api-content.md) | 2895 |
| PUT | `/api/projects/{slug}/attachments/{filename}/reading/bibtex` | editor+ | [3b](03b-api-content.md) | 2902 |
| PUT | `/api/projects/{slug}/attachments/{filename}/reading/reference` | editor+ | [3b](03b-api-content.md) | 2909 |
| GET | `/api/projects/{slug}/attachments/{filename}/highlights` | member | [3b](03b-api-content.md) | 2916 |
| POST | `/api/projects/{slug}/attachments/{filename}/highlights` | editor+ | [3b](03b-api-content.md) | 2921 |
| PUT | `/api/projects/{slug}/attachments/{filename}/highlights/{highlight_id}` | editor+ | [3b](03b-api-content.md) | 2928 |
| DELETE | `/api/projects/{slug}/attachments/{filename}/highlights/{highlight_id}` | editor+ | [3b](03b-api-content.md) | 2935 |
| GET | `/api/projects/{slug}/attachments/{filename}/annotated` | member | [3b](03b-api-content.md) | 2942 |
| PUT | `/api/projects/{slug}/attachments/{filename}/filename` | editor+ | [3b](03b-api-content.md) | 2947 |
| DELETE | `/api/projects/{slug}/attachments/{filename}` | editor+ | [3b](03b-api-content.md) | 2954 |
| PUT | `/api/projects/{slug}/items/{item_id}/folder` | editor+ | [3b](03b-api-content.md) | 2961 |
| GET | `/api/projects/{slug}/items` | member | [3b](03b-api-content.md) | 2968 |
| GET | `/api/projects/{slug}/items/{item_id}` | member | [3b](03b-api-content.md) | 2973 |
| POST | `/api/projects/{slug}/items` | editor+ | [3b](03b-api-content.md) | 2978 |
| PUT | `/api/projects/{slug}/items/{item_id}` | editor+ | [3b](03b-api-content.md) | 2985 |
| PUT | `/api/projects/{slug}/items/{item_id}/header` | editor+ | [3b](03b-api-content.md) | 2992 |
| PUT | `/api/projects/{slug}/items/{item_id}/owner` | editor+ | [3b](03b-api-content.md) | 2999 |
| PUT | `/api/projects/{slug}/items/{item_id}/filename` | editor+ | [3b](03b-api-content.md) | 3006 |
| DELETE | `/api/projects/{slug}/items/{item_id}` | editor+ | [3b](03b-api-content.md) | 3013 |
| GET | `/api/projects/{slug}/items/{item_id}/history` | member | [3b](03b-api-content.md) | 3020 |
| POST | `/api/projects/{slug}/items/{item_id}/history/{sha}/restore` | editor+ | [3b](03b-api-content.md) | 3025 |
| POST | `/api/projects/{slug}/items/{item_id}/presence` | member | [3b](03b-api-content.md) | 3032 |
| GET | `/api/projects/{slug}/events` | member | [3b](03b-api-content.md) | 3037 |
| GET | `/api/knowledge-bases/{slug}/config` | member | [3a](03a-api-identity-and-admin.md) | 3048 |
| PUT | `/api/knowledge-bases/{slug}/config` | admin | [3a](03a-api-identity-and-admin.md) | 3059 |
| POST | `/api/knowledge-bases/{slug}/archive` | admin | [3a](03a-api-identity-and-admin.md) | 3069 |
| DELETE | `/api/knowledge-bases/{slug}` | admin | [3a §6.3b](03a-api-identity-and-admin.md#63b-delete-apiknowledge-basesslug-kb_delete-_delete_kb) | *new* |
| POST | `/api/knowledge-bases/{slug}/members` | admin | [3a](03a-api-identity-and-admin.md) | 3078 |
| DELETE | `/api/knowledge-bases/{slug}/members/{username}` | admin | [3a](03a-api-identity-and-admin.md) | 3097 |
| GET | `/api/knowledge-bases/{slug}/tags` | member | [3b](03b-api-content.md) | 3107 |
| GET | `/api/knowledge-bases/{slug}/folders` | member | [3b](03b-api-content.md) | 3112 |
| POST | `/api/knowledge-bases/{slug}/folders` | editor+ | [3b](03b-api-content.md) | 3117 |
| PUT | `/api/knowledge-bases/{slug}/items/{item_id}/folder` | editor+ | [3b](03b-api-content.md) | 3124 |
| DELETE | `/api/knowledge-bases/{slug}/folders/{folder_path:path}` | editor+ | [3b](03b-api-content.md) | 3131 |
| PUT | `/api/knowledge-bases/{slug}/folders/{folder_path:path}/settings` | editor+ | [3b](03b-api-content.md) | 3138 |
| PUT | `/api/knowledge-bases/{slug}/folders/{folder_path:path}/name` | editor+ | [3b](03b-api-content.md) | 3145 |
| POST | `/api/knowledge-bases/{slug}/folders/{folder_path:path}/submodule` | editor+ | [3b](03b-api-content.md) | 3152 |
| GET | `/api/knowledge-bases/{slug}/attachments` | member | [3b](03b-api-content.md) | 3159 |
| GET | `/api/knowledge-bases/{slug}/submodule-files` | member | [3b](03b-api-content.md) | 3164 |
| GET | `/api/knowledge-bases/{slug}/submodule-file` | member | [3b](03b-api-content.md) | 3169 |
| PUT | `/api/knowledge-bases/{slug}/submodule-file` | editor+ | [3b](03b-api-content.md) | 3174 |
| POST | `/api/knowledge-bases/{slug}/submodule-entries` | editor+ | [3b](03b-api-content.md) | 3179 |
| DELETE | `/api/knowledge-bases/{slug}/submodule-entries` | editor+ | [3b](03b-api-content.md) | 3184 |
| POST | `/api/knowledge-bases/{slug}/submodule-entries/move` | editor+ | [3b](03b-api-content.md) | 3189 |
| GET | `/api/knowledge-bases/{slug}/submodule-history` | member | [3b](03b-api-content.md) | 3194 |
| POST | `/api/knowledge-bases/{slug}/submodule-history/restore` | editor+ | [3b](03b-api-content.md) | 3199 |
| POST | `/api/knowledge-bases/{slug}/submodule-upload` | editor+ | [3b](03b-api-content.md) | 3204 |
| POST | `/api/knowledge-bases/{slug}/attachments` | editor+ | [3b](03b-api-content.md) | 3209 |
| GET | `/api/knowledge-bases/{slug}/attachments/{filename}` | member | [3b](03b-api-content.md) | 3218 |
| GET | `/api/knowledge-bases/{slug}/attachments/{filename}/reading` | member | [3b](03b-api-content.md) | 3225 |
| POST | `/api/knowledge-bases/{slug}/attachments/{filename}/reading` | editor+ | [3b](03b-api-content.md) | 3230 |
| POST | `/api/knowledge-bases/{slug}/attachments/{filename}/reading/lookup` | editor+ | [3b](03b-api-content.md) | 3237 |
| PUT | `/api/knowledge-bases/{slug}/attachments/{filename}/reading/bibtex` | editor+ | [3b](03b-api-content.md) | 3244 |
| PUT | `/api/knowledge-bases/{slug}/attachments/{filename}/reading/reference` | editor+ | [3b](03b-api-content.md) | 3251 |
| GET | `/api/knowledge-bases/{slug}/attachments/{filename}/highlights` | member | [3b](03b-api-content.md) | 3258 |
| POST | `/api/knowledge-bases/{slug}/attachments/{filename}/highlights` | editor+ | [3b](03b-api-content.md) | 3263 |
| PUT | `/api/knowledge-bases/{slug}/attachments/{filename}/highlights/{highlight_id}` | editor+ | [3b](03b-api-content.md) | 3270 |
| DELETE | `/api/knowledge-bases/{slug}/attachments/{filename}/highlights/{highlight_id}` | editor+ | [3b](03b-api-content.md) | 3277 |
| GET | `/api/knowledge-bases/{slug}/attachments/{filename}/annotated` | member | [3b](03b-api-content.md) | 3284 |
| PUT | `/api/knowledge-bases/{slug}/attachments/{filename}/filename` | editor+ | [3b](03b-api-content.md) | 3289 |
| DELETE | `/api/knowledge-bases/{slug}/attachments/{filename}` | editor+ | [3b](03b-api-content.md) | 3296 |
| GET | `/api/knowledge-bases/{slug}/items` | member | [3b](03b-api-content.md) | 3303 |
| GET | `/api/knowledge-bases/{slug}/items/{item_id}` | member | [3b](03b-api-content.md) | 3308 |
| POST | `/api/knowledge-bases/{slug}/items` | editor+ | [3b](03b-api-content.md) | 3313 |
| PUT | `/api/knowledge-bases/{slug}/items/{item_id}` | editor+ | [3b](03b-api-content.md) | 3322 |
| PUT | `/api/knowledge-bases/{slug}/items/{item_id}/header` | editor+ | [3b](03b-api-content.md) | 3329 |
| PUT | `/api/knowledge-bases/{slug}/items/{item_id}/owner` | editor+ | [3b](03b-api-content.md) | 3336 |
| PUT | `/api/knowledge-bases/{slug}/items/{item_id}/filename` | editor+ | [3b](03b-api-content.md) | 3343 |
| DELETE | `/api/knowledge-bases/{slug}/items/{item_id}` | editor+ | [3b](03b-api-content.md) | 3350 |
| GET | `/api/knowledge-bases/{slug}/items/{item_id}/history` | member | [3b](03b-api-content.md) | 3357 |
| POST | `/api/knowledge-bases/{slug}/items/{item_id}/history/{sha}/restore` | editor+ | [3b](03b-api-content.md) | 3362 |
| POST | `/api/knowledge-bases/{slug}/items/{item_id}/presence` | member | [3b](03b-api-content.md) | 3367 |
| GET | `/api/knowledge-bases/{slug}/events` | member | [3b](03b-api-content.md) | 3372 |

The static client is mounted at `/` (`index.html` fallback, `Cache-Control: no-cache`) after all API routes (`main.py:3377-3389`).
