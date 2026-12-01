# DeepGu Interface System

## Direction

**Personality:** Precision & Density with Data & Analysis

**Foundation:** Cool slate

**Depth:** Borders first; shadows only for authentication and temporary overlays

DeepGu is an operational CCTV monitoring tool. The interface should feel calm, exact, and trustworthy so operators can scan camera state, review events, and act without decorative noise.

## Tokens

### Spacing
Base: 4px
Scale: 4, 8, 12, 16, 20, 24, 32, 40

### Color
- Primary: blue-600 (`#2563eb`) for navigation and primary actions
- Success: emerald-600 (`#059669`) for healthy/running states
- Danger: red-600 (`#dc2626`) only for failures, destructive actions, and high-confidence alerts
- Surfaces: white on cool slate (`#f4f6f9`)
- Text: slate-900 / slate-700 / slate-600 with WCAG AA contrast

### Radius
Scale: 5px, 7px, 10px, 14px

### Typography
Font: Pretendard/system sans; system monospace only for IDs, timestamps, and stream keys
Scale: 11, 12, 13, 14, 16, 17, 22, 24
Weights: 400, 500, 600, 700

## Patterns

### Buttons
- Default height: 36px; compact height: 30px; prominent height: 44px
- Primary blue is reserved for the next or most important action
- Destructive actions use a red label and border, not a filled red block by default
- Every interactive control has a visible keyboard focus ring

### Cards
- 1px cool-gray border, 10px radius, no default shadow
- Cards group related operational information; avoid cards nested inside cards

### Status
- Status is always expressed with text as well as color
- Small chips are reserved for state, role, or identifiers
- Metrics use tabular numerals and honest live data only

### Responsive Shell
- Desktop: fixed 232px sidebar
- Mobile: persistent bottom navigation; content becomes a single column
- Tables scroll horizontally rather than compressing labels into unreadable columns

## Decisions

| Decision | Rationale | Date |
|---|---|---|
| Borders-first depth | Dense monitoring screens need separation without visual weight. | 2026-12-01 |
| 4px spacing base | Supports compact tables and operational controls. | 2026-12-01 |
| Mobile bottom navigation | Keeps primary destinations reachable without a hidden hamburger menu. | 2026-12-01 |
| No illustrative metrics | Operational data must be sourced from the API, never decorative. | 2026-12-01 |
