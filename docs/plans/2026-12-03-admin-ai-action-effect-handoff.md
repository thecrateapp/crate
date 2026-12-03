# Handoff: Admin AI action visual treatment

## Reference

Diego’s visual reference is [“a button for AI voice assistant trigger” on Dribbble](https://dribbble.com/shots/6520583-a-button-for-AI-voice-assistant-trigger).
Use it as inspiration for an integrated AI trigger/button treatment and its living state. Do not copy its blue-violet palette: Crate’s UI is centered on cyan accent and warning yellow, with limited exceptions.

## Direction from Diego

- AI actions need a recognizable white glyph and a subtle, living multicolor signal, using Crate cyan as the anchor.
- The signal should feel attached to the button/trigger itself, not like a blurry halo or particles floating around the robot icon.
- The button should read as an AI action while staying inside Crate’s visual language. Avoid extra blue hues; keep warning yellow for warning states.
- Make the effect reusable across Admin AI actions. Known sites include:
  - `ArtistFacetInferenceAction` (artist page)
  - raw-tag facet and taxonomy inference in `GenreTagsPane`
  - `ArtistBioResearchAction`
  - album enrichment in `AlbumHeader`
  - AI artwork analysis in `ArtistArtworkGallery`
  - taxonomy-node enrichment in `GenreTaxonomyTree`
  - the text `AIButton` used for playlist-description generation
- Keep AI actions visually distinct from ordinary actions such as delete, ignore, restore, and navigation.
- Mock up the next candidate with actual `@crate/ui` controls and the Solar robot icon before applying it throughout Admin. Compare states side by side and wait for Diego’s visual direction before treating the effect as approved.
- Motion must respect `prefers-reduced-motion` and remain restrained in dense rows.

## Current state

- The four rejected effect mockups and their standalone preview/story files have been removed. The design-system preview server on port 5186 was stopped.
- The rejected `AIActionEffect` halo component and its usages were removed. AI glyphs are currently plain white; no new effect has been accepted.
- The shared dirty worktree also contains the ongoing Genres/Tags changes. Preserve them while working; do not reset or clean unrelated files.

## Existing Genres/Tags changes to preserve

- Compact common tag rows use a responsive grid. The Unmapped panel remains the reference layout.
- Row actions are aligned at the top-right of each item.
- Mapped status pill and hairline use Crate cyan accent; Unmapped uses warning yellow. Keep the hairline left-only, inset vertically, with its gray bottom separator unchanged.
- Delete is available for curated tag rows and uses the danger-red token.
- The Facet-only filter was removed. Ignored tags remain in the library but are excluded from taxonomy mapping; Unmapped now has an Ignore action, and Ignored can be restored.
- Hybrid tags retain their original tag while showing the canonical genre and facet decomposition.

## Suggested next step

Read `app/ui/AGENTS.md`, `tools/design-system-preview/AGENTS.md`, and `tools/crate-ui-showcase/AGENTS.md`. Build one focused review page under the existing port-5186 preview workflow with actual `@crate/ui` buttons and the Solar robot glyph. Use the Dribbble shot for the integrated trigger/state idea, adapt its motion and shape to Crate’s cyan-led palette, and show idle/inference states without implying an always-on toggle. Do not alter the production AI action effect until the candidate is reviewed.
