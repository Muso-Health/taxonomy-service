from taxonomy.infrastructure.acl.dev_personas import DEV_PERSONAS, DevTokenVerifier, persona


async def test_each_persona_token_yields_its_oid() -> None:
    verifier = DevTokenVerifier()
    for p in DEV_PERSONAS:
        claims = await verifier.verify(f"dev-persona.{p.name}")
        assert claims is not None
        assert claims["oid"] == p.oid


async def test_any_other_token_is_rejected() -> None:
    verifier = DevTokenVerifier()
    assert await verifier.verify("dev-persona.nobody") is None
    assert await verifier.verify("dev-persona.") is None
    assert await verifier.verify(persona("editor").oid) is None


def test_persona_oids_are_distinct() -> None:
    assert len({p.oid for p in DEV_PERSONAS}) == len(DEV_PERSONAS)
