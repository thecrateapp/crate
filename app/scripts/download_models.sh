#!/bin/bash
set -euo pipefail

# Download model assets required by the analysis worker.
#
# The Python analysis path uses Essentia's standard algorithms plus PANNs.
# The historical Essentia TensorFlow classifier heads are not referenced by the
# runtime anymore, so they are opt-in to avoid shipping hundreds of MB of dead
# model files in every analysis image.
#
# The PANNs files come from Crate's own `build-assets` release first and from
# their upstream hosts second: Zenodo has answered HTTP 403 to GitHub-hosted
# runners. Either way a file is kept only if its SHA-256 matches the value pinned
# here. The URL and checksum variables can be overridden for tests.
MODEL_DIR="${1:-/app/models}"
BASE_URL="${ESSENTIA_MODELS_URL:-https://essentia.upf.edu/models}"
PANNS_DIR="${PANNS_DIR:-/app/panns_data}"
DOWNLOAD_ESSENTIA_MODELS="${CRATE_DOWNLOAD_ESSENTIA_MODELS:-0}"
# curl retries each URL this many times with exponential backoff.
DOWNLOAD_RETRIES="${DOWNLOAD_RETRIES:-5}"
# Protocols a redirect may switch to (curl --proto-redir). Strict by default;
# the tests widen it to reach their local http server.
DOWNLOAD_REDIRECT_PROTOCOLS="${DOWNLOAD_REDIRECT_PROTOCOLS:-=https}"
BUILD_ASSETS_URL="https://github.com/thecrateapp/crate/releases/download/build-assets"

# PANNs CNN14 (Kong et al., Zenodo record 3987831, CC BY 4.0).
PANNS_CHECKPOINT_URLS="${PANNS_CHECKPOINT_URLS:-$BUILD_ASSETS_URL/Cnn14_mAP-0.431.pth https://zenodo.org/record/3987831/files/Cnn14_mAP%3D0.431.pth?download=1}"
PANNS_CHECKPOINT_SHA256="${PANNS_CHECKPOINT_SHA256:-0dc499e40e9761ef5ea061ffc77697697f277f6a960894903df3ada000e34b31}"
# AudioSet class labels (Google; dataset CC BY 4.0, ontology CC BY-SA 4.0).
PANNS_LABELS_URLS="${PANNS_LABELS_URLS:-$BUILD_ASSETS_URL/class_labels_indices.csv https://storage.googleapis.com/us_audioset/youtube_corpus/v1/csv/class_labels_indices.csv}"
PANNS_LABELS_SHA256="${PANNS_LABELS_SHA256:-cdd1049833c4b86127c2773ac0d14a2754b6a6d0d1798002ed5c66e699708429}"

mkdir -p "$MODEL_DIR"

# fetch URL DEST: one curl with retries and exponential backoff. On failure it
# names the URL and the last HTTP status and returns non-zero.
fetch() {
    local url="$1"
    local dest="$2"
    local status rc=0
    status=$(curl \
        --fail \
        --silent \
        --show-error \
        --location \
        --proto-redir "$DOWNLOAD_REDIRECT_PROTOCOLS" \
        --retry "$DOWNLOAD_RETRIES" \
        --retry-all-errors \
        --retry-max-time 600 \
        --connect-timeout 20 \
        --max-time 900 \
        --write-out '%{http_code}' \
        --output "$dest" \
        "$url") || rc=$?
    if [ "$rc" -ne 0 ]; then
        rm -f "$dest"
        echo "  ERROR: GET $url failed: HTTP ${status:-000} (curl exit $rc)" >&2
        return 1
    fi
}

sha256_of() {
    sha256sum "$1" | cut -d' ' -f1
}

download() {
    local url="$1"
    local dest="$2"
    local min_size="${3:-1000}"
    local required="${4:-1}"
    if [ ! -f "$dest" ] || [ "$(stat -c%s "$dest" 2>/dev/null || echo 0)" -lt "$min_size" ]; then
        echo "Downloading: $(basename "$dest")"
        fetch "$url" "$dest" || true
        if [ "$(stat -c%s "$dest" 2>/dev/null || echo 0)" -lt "$min_size" ]; then
            echo "  ERROR: Failed to download $(basename "$dest") from $url" >&2
            rm -f "$dest"
            if [ "$required" = "1" ]; then
                exit 1
            fi
        fi
    fi
}

# download_verified DEST SHA256 URL...: keep DEST if it already has the pinned
# checksum, else try each URL in order and keep the first file that matches.
# A mismatch is reported and the file discarded; no match from any URL exits 1.
download_verified() {
    local dest="$1"
    local expected="$2"
    shift 2
    local name actual tmp
    name=$(basename "$dest")
    if [ -f "$dest" ] && [ "$(sha256_of "$dest")" = "$expected" ]; then
        echo "Verified existing: $name"
        return 0
    fi
    rm -f "$dest"
    tmp="$dest.part"
    for url in "$@"; do
        echo "Downloading: $name from $url"
        if ! fetch "$url" "$tmp"; then
            continue
        fi
        actual=$(sha256_of "$tmp")
        if [ "$actual" != "$expected" ]; then
            echo "  ERROR: SHA-256 mismatch for $name from $url: expected $expected, got $actual" >&2
            rm -f "$tmp"
            continue
        fi
        mv "$tmp" "$dest"
        echo "  Verified: $name (sha256 $expected)"
        return 0
    done
    echo "  ERROR: no source served $name with SHA-256 $expected (tried: $*)" >&2
    exit 1
}

if [ "$DOWNLOAD_ESSENTIA_MODELS" = "1" ]; then
    # Discogs-EffNet feature extractor. Kept as an explicit compatibility path
    # for future native/ONNX experiments; disabled by default in production.
    download "$BASE_URL/feature-extractors/discogs-effnet/discogs-effnet-bs64-1.pb" "$MODEL_DIR/discogs-effnet-bs64-1.pb"
    download "$BASE_URL/feature-extractors/discogs-effnet/discogs-effnet-bs64-1.json" "$MODEL_DIR/discogs-effnet-bs64-1.json"

    # Classification heads (all use discogs-effnet embeddings).
    for model in \
        "classification-heads/danceability/danceability-discogs-effnet-1" \
        "classification-heads/mood_aggressive/mood_aggressive-discogs-effnet-1" \
        "classification-heads/mood_happy/mood_happy-discogs-effnet-1" \
        "classification-heads/mood_sad/mood_sad-discogs-effnet-1" \
        "classification-heads/mood_relaxed/mood_relaxed-discogs-effnet-1" \
        "classification-heads/voice_instrumental/voice_instrumental-discogs-effnet-1" \
        "classification-heads/mood_acoustic/mood_acoustic-discogs-effnet-1" \
        "classification-heads/mood_electronic/mood_electronic-discogs-effnet-1" \
        "classification-heads/mood_party/mood_party-discogs-effnet-1"
    do
        name=$(basename "$model")
        download "$BASE_URL/$model.pb" "$MODEL_DIR/$name.pb"
        download "$BASE_URL/$model.json" "$MODEL_DIR/$name.json"
    done

    echo "Essentia compatibility models downloaded to $MODEL_DIR"
else
    echo "Skipping legacy Essentia TensorFlow model downloads"
fi

# PANNs CNN14 model (~300MB) + AudioSet labels
mkdir -p "$PANNS_DIR"

# The URL lists are space-separated; read -a splits them without globbing the "?".
read -r -a checkpoint_urls <<< "$PANNS_CHECKPOINT_URLS"
read -r -a labels_urls <<< "$PANNS_LABELS_URLS"
download_verified "$PANNS_DIR/Cnn14_mAP=0.431.pth" "$PANNS_CHECKPOINT_SHA256" "${checkpoint_urls[@]}"
download_verified "$PANNS_DIR/class_labels_indices.csv" "$PANNS_LABELS_SHA256" "${labels_urls[@]}"

# The image redistributes both files, so their attribution ships beside the
# other model licences in $MODEL_DIR.
printf '%s\n' \
    "Cnn14_mAP=0.431.pth: PANNs CNN14 by Qiuqiang Kong, Yin Cao, Turab Iqbal, Yuxuan" \
    "Wang, Wenwu Wang and Mark D. Plumbley, \"PANNs: Large-Scale Pretrained Audio Neural" \
    "Networks for Audio Pattern Recognition (Pretrained Models)\", Zenodo record 3987831," \
    "https://doi.org/10.5281/zenodo.3987831, licensed CC BY 4.0" \
    "(https://creativecommons.org/licenses/by/4.0/). Unmodified." \
    "class_labels_indices.csv: AudioSet class labels by Google LLC," \
    "https://research.google.com/audioset/download.html; the AudioSet dataset is" \
    "licensed CC BY 4.0 and its ontology CC BY-SA 4.0" \
    "(https://creativecommons.org/licenses/by-sa/4.0/). Unmodified." \
    > "$MODEL_DIR/panns.NOTICE"

echo "PANNs model downloaded to $PANNS_DIR"

ls -la "$PANNS_DIR"
