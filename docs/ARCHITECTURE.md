# Architecture

```mermaid
flowchart LR
    subgraph Immich["Immich Server"]
        IAPI["REST API (/albums, /search/*, /memories, /faces, /assets)"]
    end

    subgraph FTI["Frame the Immich Container (:8080 / host :8095)"]
        UI["React + Tailwind Web UI"]
        API["FastAPI Backend & Webhooks"]
        CUR["Runtime Curation Engine"]
        COMP["4K Composer (Face Crop, Portrait Diptychs & Edits)"]
        SCHED["Per-TV Scheduler & Watch Guard"]
        HA["Home Assistant Core (MQTT Discovery & REST)"]
        DB[("SQLite Ledger, Snapshots & Tokens (/data)")]
    end

    subgraph LAN["Local Network"]
        TV1["Living Room Frame (wss:8002 + D2D)"]
        TV2["Bedroom Frame (wss:8002 + D2D)"]
        HASS["Home Assistant / MQTT Broker"]
    end

    UI <--> API
    API <--> DB
    SCHED --> CUR
    CUR --> IAPI
    CUR --> COMP
    SCHED --> TV1
    SCHED --> TV2
    HA <--> HASS
```
