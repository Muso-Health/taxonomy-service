"""The generated OpenAPI document lists the own instructions, analysis profile and taxonomy
by-slug routes with their methods, and the service read schemas have their shapes."""

from fastapi.testclient import TestClient

OWN_INSTRUCTIONS_ROUTES = {
    ("post", "/own-instructions"),
    ("get", "/own-instructions/{key}"),
    ("post", "/own-instructions/{key}/drafts"),
    ("patch", "/own-instructions/{key}/versions/{version}"),
    ("get", "/own-instructions/{key}/versions/{version}/validation"),
    ("post", "/own-instructions/{key}/versions/{version}/submit"),
    ("post", "/own-instructions/{key}/versions/{version}/signatures"),
    ("post", "/own-instructions/{key}/active"),
    ("post", "/own-instructions/{key}/versions/{version}/deprecate"),
    ("get", "/service/own-instructions/{key}/active"),
    ("get", "/service/own-instructions/{key}/versions/{version}"),
}


def test_the_own_instructions_routes_are_documented(anonymous: TestClient) -> None:
    document = anonymous.get("/openapi.json").json()
    documented = {
        (method, path)
        for path, operations in document["paths"].items()
        for method in operations
        if path.startswith(("/own-instructions", "/service/own-instructions"))
    }
    assert documented == OWN_INSTRUCTIONS_ROUTES


def test_the_service_read_has_the_prompt_read_shape(anonymous: TestClient) -> None:
    schemas = anonymous.get("/openapi.json").json()["components"]["schemas"]
    own, prompt = schemas["ServiceOwnInstructionsOut"], schemas["ServicePromptOut"]
    expected = {"key", "version", "status", "body"}
    assert set(own["properties"]) == set(prompt["properties"]) == expected
    assert own["required"] == prompt["required"]


ANALYSIS_PROFILE_ROUTES = {
    ("post", "/analysis-profiles"),
    ("get", "/analysis-profiles/{key}"),
    ("post", "/analysis-profiles/{key}/drafts"),
    ("patch", "/analysis-profiles/{key}/versions/{version}"),
    ("get", "/analysis-profiles/{key}/versions/{version}/validation"),
    ("post", "/analysis-profiles/{key}/versions/{version}/submit"),
    ("post", "/analysis-profiles/{key}/versions/{version}/signatures"),
    ("post", "/analysis-profiles/{key}/active"),
    ("post", "/analysis-profiles/{key}/versions/{version}/deprecate"),
    ("get", "/service/analysis-profiles/{key}/active"),
    ("get", "/service/analysis-profiles/{key}/versions/{version}"),
}
SERVICE_TAXONOMY_ROUTES = {
    ("get", "/service/taxonomies/{taxonomy_id}/active"),
    ("get", "/service/taxonomies/{taxonomy_id}/versions/{version}"),
    ("get", "/service/taxonomies/by-slug/{slug}/active"),
    ("get", "/service/taxonomies/by-slug/{slug}/versions/{version}"),
}


def _documented(client: TestClient, *prefixes: str) -> set[tuple[str, str]]:
    document = client.get("/openapi.json").json()
    return {
        (method, path)
        for path, operations in document["paths"].items()
        for method in operations
        if path.startswith(prefixes)
    }


def test_the_analysis_profile_routes_are_documented(anonymous: TestClient) -> None:
    documented = _documented(anonymous, "/analysis-profiles", "/service/analysis-profiles")
    assert documented == ANALYSIS_PROFILE_ROUTES


def test_the_taxonomy_service_reads_by_id_and_by_slug_are_documented(
    anonymous: TestClient,
) -> None:
    assert _documented(anonymous, "/service/taxonomies") == SERVICE_TAXONOMY_ROUTES


def test_the_analysis_profile_service_read_carries_the_digest_and_the_pieces(
    anonymous: TestClient,
) -> None:
    schemas = anonymous.get("/openapi.json").json()["components"]["schemas"]
    read = schemas["ServiceAnalysisProfileOut"]
    expected = {"key", "version", "status", "digest", "taxonomy", "prompt", "own_instructions"}
    assert set(read["properties"]) == set(read["required"]) == expected
    assert set(schemas["ServiceProfileTaxonomyOut"]["properties"]) == {"slug", "version", "terms"}
    assert set(schemas["ServiceProfilePromptOut"]["properties"]) == {"key", "version", "body"}
    assert set(schemas["ServiceProfileOwnInstructionsOut"]["properties"]) == {
        "key",
        "version",
        "body",
    }


def test_a_taxonomy_slug_is_required_at_creation_and_not_patchable(anonymous: TestClient) -> None:
    schemas = anonymous.get("/openapi.json").json()["components"]["schemas"]
    assert "slug" in schemas["TaxonomyIn"]["required"]
    assert "slug" not in schemas["TaxonomyPatch"]["properties"]
