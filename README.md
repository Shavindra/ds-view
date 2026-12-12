# DS View

A read-only desktop viewer for DataLad projects and DataLad Concepts catalogues on macOS and Windows. Open a project folder to browse its papers, linked datasets, files and original metadata.

DS View opens the same catalogue interface as shacl-py inside a Tauri desktop window. The viewer uses [shacl-py](https://github.com/Shavindra/shacl-py) and the [DataLad MetaLad API](https://docs.datalad.org/projects/metalad/en/stable/generated/datalad.api.meta_dump.html). See the [DataLad Concepts Toolkit](https://concepts.datalad.org/) and [shacl-vue](https://github.com/psychoinformatics-de/shacl-vue) for the original schema and viewer projects.

## Install

Download the DMG for Apple Silicon or the Windows x64 setup executable from
[GitHub Releases](https://github.com/Shavindra/ds-view/releases). Check the
file's SHA256 against `SHA256SUMS` before installing. Drag the macOS app to
Applications or run the Windows installer. Beta builds are unsigned.
Use **About** to see the DS View and shacl-py versions, upstream commit and wheel
hash. **View releases** opens the download page for manual updates.

Choose **Open project folder** to browse the catalogue. The desktop app includes the reference list, paper figures, methods, terms, project collections and interactive graph from the bundled shacl-py revision. The app includes Python, DataLad, MetaLad and a private Git executable for reading metadata. It works independently of other DataLad or Git installations. The viewer reads stored dataset and file metadata, shows local availability and never runs `datalad get`. Use **Refresh** to reread the project after changing metadata with the CLI.

## Build from source

Install Node.js 22.12 or later, Python 3.14, Git and stable Rust with Cargo. On macOS, install the Xcode Command Line Tools with `xcode-select --install` if needed. On Windows, install the Microsoft C++ Build Tools as described in the [Tauri prerequisites](https://v2.tauri.app/start/prerequisites/).

Install Rust with [rustup](https://rustup.rs/), then open a new terminal. If Rust is already installed on macOS, `. "$HOME/.cargo/env"` loads the default rustup installation into the current shell. Check the toolchain and build from the repository root.

```sh
rustc --version
cargo --version
npm ci
npm run desktop
```

Both `npm run desktop` and `npm run package` use the pinned shacl-py research
wheel in `reader/shacl-py.json`. The build checks its SHA256 and installs
hash-locked dependencies into `.reader-build/venv`. Inspect the result with
`ds-reader --build-info`. The viewer command is `ds-reader --view FOLDER`.
Opening an attachment requires a click. Project sync providers stay disabled.

While the first engine beta is awaiting publication, prepare the exact candidate
before running `npm run desktop` or `npm run package`.

~~~sh
python -m pip install build packaging hatchling==1.33.0
python scripts/update_engine.py --wheel .reader-build
~~~

For an installer use `npm run package -- --bundles dmg` on macOS or
`npm run package -- --bundles nsis` on Windows. The installer goes in
`src-tauri/target/release/bundle/`. CI tests both the installed viewer
and a real MetaLad store. Release jobs reject unpublished candidate wheels.

The desktop shell handles the folder picker, refresh and links to the system browser. Each selected project opens a read-only shacl-py viewer on a private loopback address. The current project stays open until a replacement has rendered. If startup stalls or the process exits, use **Retry** to reopen the last selection. Closing the window stops both readers. The app bundles IBM Plex Sans, IBM Plex Mono and Source Serif 4 for offline use. The project can customise the header through its existing `.shacl-py/config.yaml`.

The embedded Git build comes from [Dugite Native 2.56.1](https://github.com/desktop/dugite-native/tree/v2.56.1). Its matching sources are [Git](https://github.com/git/git/tree/v2.56.1) and [Git for Windows](https://github.com/git-for-windows/git). The app includes the [Git licence](licenses/git-COPYING.txt).

## Releases

Target `develop` for feature PRs and use Conventional Commit subjects.
Configure the GitHub App with the `RELEASE_APP_ID` variable and
`RELEASE_APP_PRIVATE_KEY` secret and grant contents and pull requests write
access. Set `develop` as the default branch for scheduled dependency checks.
The daily check proposes an exact PyPI pin, verified against the upstream
GitHub release. Once the first stable engine is selected, updates stay stable.
Regenerate the transitive dependency lock using the command in its header.

Pushes to `develop` update `release/beta` for review against `main` after
the engine has been published. The first release is `v0.1.0-beta.1`. Each
accepted release increments the independent beta number. The release PR merge
runs both installation checks before publishing the installers and SHA256SUMS
to GitHub Releases. Merge the subsequent sync PR into `develop` with a merge commit.
