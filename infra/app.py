"""The SearchOps platform on AWS, as one CDK stack.

    pip install -r infra/requirements.txt
    cd infra && npx aws-cdk@2 synth

It has been synthesised and unit-tested. It has not been deployed. Deploying it costs money from the
first minute: the message broker, the search domain and the database all bill by the hour.
"""

from __future__ import annotations

import os

import aws_cdk as cdk
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_elasticloadbalancingv2 as elb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_logs as logs
from aws_cdk import aws_msk as msk
from aws_cdk import aws_opensearchservice as opensearch
from aws_cdk import aws_rds as rds
from aws_cdk import aws_secretsmanager as secrets
from constructs import Construct

DEFAULT_MODEL = "global.anthropic.claude-sonnet-4-5-20250929-v1:0"


class SearchOpsStack(cdk.Stack):
    def __init__(self, scope: Construct, name: str, *, model_id: str = DEFAULT_MODEL, **options) -> None:
        super().__init__(scope, name, **options)
        self.model_id = model_id
        self.vpc = ec2.Vpc(self, "Vpc", max_azs=2, nat_gateways=1)
        self.services = ec2.SecurityGroup(self, "Services", vpc=self.vpc, description="SearchOps services")
        self.services.add_ingress_rule(self.services, ec2.Port.all_tcp(), "services talk to each other")
        self.cluster = ecs.Cluster(
            self,
            "Cluster",
            vpc=self.vpc,
            cluster_name="searchops",
            default_cloud_map_namespace=ecs.CloudMapNamespaceOptions(name="searchops.internal"),
        )

        self._database()
        self._search_domain()
        self._broker()
        self._run_services()

    # --- State --------------------------------------------------------------------------------------

    def _database(self) -> None:
        self.database = rds.DatabaseInstance(
            self,
            "Catalogue",
            engine=rds.DatabaseInstanceEngine.postgres(version=rds.PostgresEngineVersion.of("17", "17")),
            instance_type=ec2.InstanceType("t4g.medium"),
            vpc=self.vpc,
            database_name="searchops",
            credentials=rds.Credentials.from_generated_secret("searchops"),
            storage_encrypted=True,
            deletion_protection=True,
            backup_retention=cdk.Duration.days(7),
            removal_policy=cdk.RemovalPolicy.SNAPSHOT,
        )
        self.database.connections.allow_default_port_from(self.services)

    def _search_domain(self) -> None:
        self.domain = opensearch.Domain(
            self,
            "Search",
            version=opensearch.EngineVersion.open_search("3.1"),
            vpc=self.vpc,
            vpc_subnets=[ec2.SubnetSelection(subnets=self.vpc.private_subnets[:2])],
            zone_awareness=opensearch.ZoneAwarenessConfig(availability_zone_count=2),
            capacity=opensearch.CapacityConfig(
                data_nodes=2, data_node_instance_type="r7g.large.search", multi_az_with_standby_enabled=False
            ),
            ebs=opensearch.EbsOptions(volume_size=50),
            enforce_https=True,
            node_to_node_encryption=True,
            encryption_at_rest=opensearch.EncryptionAtRestOptions(enabled=True),
            fine_grained_access_control=opensearch.AdvancedSecurityOptions(master_user_name="searchops"),
            access_policies=[
                iam.PolicyStatement(actions=["es:ESHttp*"], principals=[iam.AnyPrincipal()], resources=["*"])
            ],
            removal_policy=cdk.RemovalPolicy.RETAIN,
        )
        self.domain.connections.allow_from(self.services, ec2.Port.tcp(443))

    def _broker(self) -> None:
        group = ec2.SecurityGroup(self, "Broker", vpc=self.vpc, description="Kafka brokers")
        group.add_ingress_rule(self.services, ec2.Port.tcp(9094), "TLS from the services")
        self.kafka = msk.CfnCluster(
            self,
            "Kafka",
            cluster_name="searchops",
            kafka_version="3.9.x",
            number_of_broker_nodes=2,
            broker_node_group_info=msk.CfnCluster.BrokerNodeGroupInfoProperty(
                instance_type="kafka.m7g.large",
                client_subnets=[s.subnet_id for s in self.vpc.private_subnets[:2]],
                security_groups=[group.security_group_id],
                storage_info=msk.CfnCluster.StorageInfoProperty(
                    ebs_storage_info=msk.CfnCluster.EBSStorageInfoProperty(volume_size=100)
                ),
            ),
            encryption_info=msk.CfnCluster.EncryptionInfoProperty(
                encryption_in_transit=msk.CfnCluster.EncryptionInTransitProperty(client_broker="TLS", in_cluster=True)
            ),
        )
        lookup = cdk.custom_resources.AwsCustomResource(
            self,
            "Brokers",
            install_latest_aws_sdk=False,
            on_update=cdk.custom_resources.AwsSdkCall(
                service="Kafka",
                action="getBootstrapBrokers",
                parameters={"ClusterArn": self.kafka.attr_arn},
                physical_resource_id=cdk.custom_resources.PhysicalResourceId.of("searchops-brokers"),
            ),
            policy=cdk.custom_resources.AwsCustomResourcePolicy.from_sdk_calls(resources=[self.kafka.attr_arn]),
        )
        self.brokers = lookup.get_response_field("BootstrapBrokerStringTls")

    # --- Services -----------------------------------------------------------------------------------

    def _secret(self, name: str) -> secrets.Secret:
        return secrets.Secret(
            self,
            name,
            generate_secret_string=secrets.SecretStringGenerator(exclude_punctuation=True, password_length=40),
        )

    def _run_services(self) -> None:
        repo = os.path.join(os.path.dirname(__file__), "..")
        platform = ecs.ContainerImage.from_asset(os.path.join(repo, "platform"))
        ops = ecs.ContainerImage.from_asset(repo, file="ops/Dockerfile", exclude=["infra/cdk.out"])
        admin, tools, operator = self._secret("AdminToken"), self._secret("ToolSecret"), self._secret("OperatorToken")
        reader, proposer = self._secret("ReaderPassword"), self._secret("ProposerPassword")
        password = ecs.Secret.from_secrets_manager(self.database.secret, "password")
        address = self.database.db_instance_endpoint_address

        kafka = {"KAFKA_BOOTSTRAP": self.brokers, "KAFKA_SECURITY_PROTOCOL": "SSL"}
        search = {"OPENSEARCH_URL": f"https://{self.domain.domain_endpoint}", "OPENSEARCH_USER": "searchops"}
        search_password = ecs.Secret.from_secrets_manager(self._search_secret(), "password")
        java_env = {
            **kafka,
            **search,
            "DATABASE_JDBC_URL": f"jdbc:postgresql://{address}:5432/searchops?sslmode=require",
            "KAFKA_REPLICATION": "2",
        }
        java_secrets = {
            "DATABASE_PASSWORD": password,
            "OPENSEARCH_PASSWORD": search_password,
            "ADMIN_TOKEN": ecs.Secret.from_secrets_manager(admin),
        }
        python_env = {
            **kafka,
            **search,
            "DATABASE_HOST": f"{address}:5432",
            "CATALOG_URL": "http://catalog.searchops.internal:8081",
            "INDEXER_URL": "http://indexer.searchops.internal:8082",
            "SEARCH_URL": "http://search.searchops.internal:8083",
        }
        tool_secrets = {
            "OPENSEARCH_PASSWORD": search_password,
            "ADMIN_TOKEN": ecs.Secret.from_secrets_manager(admin),
            "MCP_SECRET": ecs.Secret.from_secrets_manager(tools),
            "READER_PASSWORD": ecs.Secret.from_secrets_manager(reader),
            "PROPOSER_PASSWORD": ecs.Secret.from_secrets_manager(proposer),
        }

        self._service("catalog", platform, 8081, ["catalog"], java_env, java_secrets)
        self._service("indexer", platform, 8082, ["indexer"], java_env, java_secrets, cpu=2048, memory=4096)
        self._service("search", platform, 8083, ["search"], java_env, java_secrets, count=2)
        # The tool servers never get the catalogue's admin password.
        self._service(
            "mcp",
            ops,
            8090,
            ["python", "-m", "searchops.mcp_servers.app"],
            {**python_env, "MCP_HOST": "0.0.0.0", "MCP_URL": "http://mcp.searchops.internal:8090"},
            tool_secrets,
        )
        control = self._service(
            "control",
            ops,
            8084,
            ["uvicorn", "searchops.control.api:app", "--host", "0.0.0.0", "--port", "8084"],
            {
                **python_env,
                "MCP_URL": "http://mcp.searchops.internal:8090",
                "MODEL_PROVIDER": "bedrock",
                "MODEL_ID": self.model_id,
                "ECS_CLUSTER": self.cluster.cluster_name,
            },
            {
                **tool_secrets,
                "DATABASE_PASSWORD": password,
                "OPERATOR_TOKEN": ecs.Secret.from_secrets_manager(operator),
            },
        )
        role = control.task_definition.task_role
        role.add_to_principal_policy(
            iam.PolicyStatement(
                actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                resources=[
                    "arn:aws:bedrock:*::foundation-model/*",
                    f"arn:aws:bedrock:*:{self.account}:inference-profile/*",
                ],
            )
        )
        # Only the control plane may restart a service, and only these two.
        role.add_to_principal_policy(
            iam.PolicyStatement(
                actions=["ecs:UpdateService"],
                resources=[
                    f"arn:aws:ecs:{self.region}:{self.account}:service/searchops/{name}"
                    for name in ("catalog", "indexer")
                ],
            )
        )

        balancer = elb.ApplicationLoadBalancer(self, "Internal", vpc=self.vpc, internet_facing=False)
        listener = balancer.add_listener("Http", port=80, open=False)
        listener.add_targets(
            "Control",
            port=8084,
            protocol=elb.ApplicationProtocol.HTTP,
            targets=[control],
            health_check=elb.HealthCheck(path="/health"),
        )
        cdk.CfnOutput(self, "ControlPlane", value=balancer.load_balancer_dns_name)

    def _search_secret(self) -> secrets.ISecret:
        """The domain generates its master password into a secret of its own."""
        return self.domain.node.find_child("MasterUser")

    def _service(self, name, image, port, command, env, secret, *, cpu=512, memory=1024, count=1) -> ecs.FargateService:
        task = ecs.FargateTaskDefinition(
            self,
            f"{name}-task",
            cpu=cpu,
            memory_limit_mib=memory,
            runtime_platform=ecs.RuntimePlatform(cpu_architecture=ecs.CpuArchitecture.X86_64),
        )
        task.add_container(
            name,
            image=image,
            command=command,
            environment=env,
            secrets=secret,
            port_mappings=[ecs.PortMapping(container_port=port)],
            logging=ecs.LogDrivers.aws_logs(stream_prefix=name, log_retention=logs.RetentionDays.ONE_MONTH),
        )
        return ecs.FargateService(
            self,
            name,
            cluster=self.cluster,
            task_definition=task,
            desired_count=count,
            service_name=name,
            security_groups=[self.services],
            circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=True),
            min_healthy_percent=100,
            cloud_map_options=ecs.CloudMapOptions(name=name),
        )


if __name__ == "__main__":
    app = cdk.App()
    SearchOpsStack(
        app,
        "SearchOps",
        env=cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region=os.environ.get("CDK_DEFAULT_REGION")),
    )
    app.synth()
