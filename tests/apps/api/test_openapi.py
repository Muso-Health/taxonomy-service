"""The generated OpenAPI document lists the own instructions routes with their methods, and
the service read schema mirrors the prompt's."""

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
