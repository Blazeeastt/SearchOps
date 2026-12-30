"""Checks the synthesised template. Nothing here talks to AWS."""

import aws_cdk as cdk
import pytest
from app import SearchOpsStack
from aws_cdk.assertions import Match, Template


@pytest.fixture(scope="module")
def template() -> Template:
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    return Template.from_stack(SearchOpsStack(app, "Test"))


def _container(template: Template, name: str) -> dict:
    tasks = template.find_resources("AWS::ECS::TaskDefinition").values()
    return next(c for t in tasks for c in t["Properties"]["ContainerDefinitions"] if c["Name"] == name)


def test_every_service_runs(template):
    names = {s["Properties"]["ServiceName"] for s in template.find_resources("AWS::ECS::Service").values()}
    assert names == {"catalog", "indexer", "search", "mcp", "control"}


def test_the_tool_servers_never_get_the_admin_password(template):
    assert "DATABASE_PASSWORD" not in {s["Name"] for s in _container(template, "mcp")["Secrets"]}
    assert "DATABASE_PASSWORD" in {s["Name"] for s in _container(template, "control")["Secrets"]}


def test_no_password_sits_in_plain_environment(template):
    for name in ("catalog", "indexer", "search", "mcp", "control"):
        for variable in _container(template, name)["Environment"]:
            assert not any(word in variable["Name"] for word in ("PASSWORD", "TOKEN", "SECRET"))


def test_data_is_encrypted_and_private(template):
    template.has_resource_properties(
        "AWS::RDS::DBInstance", {"StorageEncrypted": True, "PubliclyAccessible": Match.absent()}
    )
    template.has_resource_properties(
        "AWS::OpenSearchService::Domain",
        {
            "EncryptionAtRestOptions": {"Enabled": True},
            "NodeToNodeEncryptionOptions": {"Enabled": True},
            "DomainEndpointOptions": Match.object_like({"EnforceHTTPS": True}),
        },
    )
    template.has_resource_properties(
        "AWS::MSK::Cluster", {"EncryptionInfo": {"EncryptionInTransit": {"ClientBroker": "TLS", "InCluster": True}}}
    )
    template.has_resource_properties("AWS::ElasticLoadBalancingV2::LoadBalancer", {"Scheme": "internal"})


def test_only_the_control_plane_may_restart_services(template):
    allowed = [
        p
        for p in template.find_resources("AWS::IAM::Policy").values()
        if "ecs:UpdateService" in str(p["Properties"]["PolicyDocument"])
    ]
    assert len(allowed) == 1
