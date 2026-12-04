import pytest

from crate.api.browse_shared import build_artist_genre_profile, build_genre_profile


@pytest.mark.parametrize(
    ("genre_rows", "artist_tags", "source", "weight"),
    [
        (
            [{"name": "80s hardcore", "slug": "80s-hardcore", "weight": 0.8}],
            [],
            None,
            0.8,
        ),
        ([], ["80s hardcore"], "enrichment", 1.0),
        (
            [
                {"name": "80s hardcore", "slug": "80s-hardcore", "weight": 0.8},
                {
                    "name": "Hardcore-Punk",
                    "slug": "hardcore-punk",
                    "weight": 0.5,
                    "source": "manual",
                },
                {"name": "noise rock", "slug": "noise-rock", "weight": 0.3},
            ],
            [],
            "manual",
            0.8,
        ),
    ],
)
def test_artist_genre_profile_projects_hybrids_before_limiting(
    genre_rows, artist_tags, source, weight
):
    profile = build_artist_genre_profile(
        genre_rows,
        {
            "hardcore-punk": {
                "name": "hardcore punk",
                "raw_tags": [{"slug": "80s-hardcore"}],
            }
        },
        {"80s-hardcore": "hardcore-punk"}.get,
        artist_tags=artist_tags,
        limit=2,
    )

    assert [
        (item["slug"], item["name"], item["source"], item["weight"]) for item in profile
    ] == [
        ("hardcore-punk", "hardcore punk", source, weight),
        *([("noise-rock", "noise rock", None, 0.3)] if source == "manual" else []),
    ]


def test_build_genre_profile_percent_reflects_relative_strength_not_share() -> None:
    profile = build_genre_profile(
        [
            {"name": "hardcore", "weight": 1.0, "source": "enrichment"},
            {"name": "mathcore", "weight": 0.88, "source": "enrichment"},
            {"name": "metalcore", "weight": 0.76, "source": "enrichment"},
            {"name": "chaotic hardcore", "weight": 0.64, "source": "enrichment"},
            {"name": "noisecore", "weight": 0.52, "source": "enrichment"},
        ]
    )

    assert [item["name"] for item in profile] == [
        "hardcore",
        "mathcore",
        "metalcore",
        "chaotic hardcore",
        "noisecore",
    ]
    assert [item["percent"] for item in profile] == [100, 88, 76, 64, 52]
    assert round(sum(item["share"] for item in profile), 4) == 1.0


def test_build_genre_profile_keeps_equal_direct_tags_equal() -> None:
    profile = build_genre_profile(
        [
            {"name": "post-hardcore", "weight": 0.5, "source": "tags"},
            {"name": "screamo", "weight": 0.5, "source": "tags"},
        ]
    )

    assert [item["percent"] for item in profile] == [100, 100]
    assert [item["share"] for item in profile] == [0.5, 0.5]
