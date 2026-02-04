# BMAD for Voice Assistant

This folder contains BMAD (Brian's Methodology for AI Development) configuration.

## Structure

```
_bmad/
├── _config/           # Configuration files
│   ├── manifest.yaml  # BMAD installation info
│   └── agents/        # Agent customizations
├── bmm/               # BMAD Method Module (agents, workflows)
│   ├── agents/        # Agent definitions
│   └── docs/          # BMAD documentation
└── README.md          # This file
```

## Usage

The BMAD agents can be invoked via MCP when working in this project:
- `analyst` - Code analysis and risk assessment
- `architect` - System architecture design
- `dev` - Development workflows
- `ux-designer` - UI/UX review

## Removal

To completely remove BMAD from this project:
```bash
rm -rf _bmad
```

That's it! Everything is contained in this single folder.
