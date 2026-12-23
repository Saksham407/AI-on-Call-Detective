# Third-party libraries and licences

Direct dependencies declared in this repository:

| Library | Version constraint | Licence | Used by |
| --- | --- | --- | --- |
| pydantic | `>=2,<3` | MIT | `agent/requirements.txt`, `platform/agent/requirements.txt` |
| requests | `>=2.31` / `==2.32.3` | Apache-2.0 | `agent/`, `platform/agent/`, `platform/ingestion/` |
| PyYAML | `==6.0.2` | MIT | `platform/agent/`, `platform/ingestion/`, `platform/api/` |
| psycopg[binary] | `==3.2.3` | LGPL-3.0-only (the bundled `libpq` is PostgreSQL Licence) | `platform/agent/`, `platform/ingestion/` |
| fastapi | `==0.115.6` | MIT | `platform/api/`, `service/` |
| uvicorn | `==0.34.0` | BSD-3-Clause | `platform/api/`, `service/` |
| streamlit | `>=1.38,<2` | Apache-2.0 | `ui/`, `demo/` |
| pytest | `==8.3.4` | MIT | `platform/ingestion/` (tests) |

Notable transitive dependencies resolved by the above packages:

| Library | Licence |
| --- | --- |
| pydantic-core | MIT |
| annotated-types | MIT |
| typing-extensions | PSF-2.0 |
| urllib3 | MIT |
| certifi | MPL-2.0 |
| charset-normalizer | MIT |
| idna | BSD-3-Clause |
| starlette | BSD-3-Clause |
| anyio | MIT |
| sniffio | MIT |
| click | BSD-3-Clause |
| h11 | MIT |
| pluggy | MIT |
| iniconfig | MIT |
| packaging | Apache-2.0 OR BSD-2-Clause |

Container base images and services:

| Component | Licence |
| --- | --- |
| `python:3.12-slim` image | PSF-2.0 and Debian package licences |
| Git (installed in the agent image) | GPL-2.0-only |
| PostgreSQL database service | PostgreSQL Licence |
