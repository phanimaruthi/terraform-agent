"""
tests/test_reconciler.py — Unit tests for ArchitectureReconciler & Semantic Fidelity Engine
"""

import tempfile
import unittest
from pathlib import Path

from utils.architecture_reconciler import ArchitectureReconciler


class TestArchitectureReconciler(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.workspace = Path(self.tmpdir)
        self.reconciler = ArchitectureReconciler(min_pass_score=75)

    def test_complete_hub_spoke_passes_fidelity(self):
        main_tf = """
        resource "aws_vpc" "hub_vpc" { cidr_block = "10.0.0.0/16" }
        resource "aws_vpc" "spoke_prod" { cidr_block = "10.1.0.0/16" }
        resource "aws_vpc" "spoke_test" { cidr_block = "10.2.0.0/16" }
        resource "aws_vpc" "spoke_dev"  { cidr_block = "10.3.0.0/16" }

        resource "aws_subnet" "sub1" { vpc_id = aws_vpc.hub_vpc.id }
        resource "aws_subnet" "sub2" { vpc_id = aws_vpc.hub_vpc.id }
        resource "aws_subnet" "sub3" { vpc_id = aws_vpc.spoke_prod.id }
        resource "aws_subnet" "sub4" { vpc_id = aws_vpc.spoke_prod.id }
        resource "aws_subnet" "sub5" { vpc_id = aws_vpc.spoke_test.id }
        resource "aws_subnet" "sub6" { vpc_id = aws_vpc.spoke_test.id }
        resource "aws_subnet" "sub7" { vpc_id = aws_vpc.spoke_dev.id }
        resource "aws_subnet" "sub8" { vpc_id = aws_vpc.spoke_dev.id }

        resource "aws_route_table_association" "rta1" { subnet_id = aws_subnet.sub1.id }
        resource "aws_route_table_association" "rta2" { subnet_id = aws_subnet.sub2.id }
        resource "aws_route_table_association" "rta3" { subnet_id = aws_subnet.sub3.id }
        resource "aws_route_table_association" "rta4" { subnet_id = aws_subnet.sub4.id }

        resource "aws_ec2_transit_gateway" "tgw" {}
        resource "aws_ec2_transit_gateway_vpc_attachment" "att1" { transit_gateway_id = aws_ec2_transit_gateway.tgw.id }
        resource "aws_ec2_transit_gateway_vpc_attachment" "att2" { transit_gateway_id = aws_ec2_transit_gateway.tgw.id }
        resource "aws_ec2_transit_gateway_vpc_attachment" "att3" { transit_gateway_id = aws_ec2_transit_gateway.tgw.id }
        resource "aws_ec2_transit_gateway_vpc_attachment" "att4" { transit_gateway_id = aws_ec2_transit_gateway.tgw.id }
        resource "aws_ec2_transit_gateway_route_table" "tgw_rt" { transit_gateway_id = aws_ec2_transit_gateway.tgw.id }
        resource "aws_ec2_transit_gateway_route_table_association" "tgw_assoc" { transit_gateway_route_table_id = aws_ec2_transit_gateway_route_table.tgw_rt.id }

        resource "aws_internet_gateway" "hub_igw" { vpc_id = aws_vpc.hub_vpc.id }
        resource "aws_nat_gateway" "nat1" { subnet_id = aws_subnet.sub1.id }
        resource "aws_nat_gateway" "nat2" { subnet_id = aws_subnet.sub3.id }
        resource "aws_nat_gateway" "nat3" { subnet_id = aws_subnet.sub5.id }
        resource "aws_nat_gateway" "nat4" { subnet_id = aws_subnet.sub7.id }

        resource "aws_wafv2_web_acl" "waf" {}
        resource "aws_wafv2_web_acl_association" "waf_assoc" {}
        resource "aws_networkfirewall_firewall" "nfw" {}
        resource "aws_networkfirewall_firewall_policy" "nfw_pol" {}
        resource "aws_route53_resolver_endpoint" "r53" {}
        resource "aws_directory_service_directory" "ad" {}
        resource "aws_vpc_endpoint" "ssm" {}
        resource "aws_vpn_connection" "vpn" {}

        resource "aws_lb" "alb" {}
        resource "aws_lb_listener" "listener" { load_balancer_arn = aws_lb.alb.arn }
        resource "aws_lb_target_group" "tg" {}

        resource "aws_security_group" "alb_sg" {}
        resource "aws_security_group" "app_sg" {}
        resource "aws_security_group" "db_sg" {}

        resource "aws_db_subnet_group" "dbsg" {}
        resource "aws_db_instance" "rds" {
          multi_az = true
          db_subnet_group_name = aws_db_subnet_group.dbsg.name
        }
        resource "aws_cloudwatch_log_group" "cw" {}
        """
        (self.workspace / "main.tf").write_text(main_tf, encoding="utf-8")
        report = self.reconciler.reconcile(
            workspace_dir=self.workspace,
            architecture_json={"cloud_provider": "aws"},
            cloud_provider="aws",
        )
        self.assertGreaterEqual(report.overall_score, 80)
        self.assertIn("APPROVED", report.status)
        self.assertEqual(len(report.critical_gaps), 0)

    def test_missing_waf_and_associations_reports_gaps(self):
        main_tf = """
        resource "aws_vpc" "hub_vpc" { cidr_block = "10.0.0.0/16" }
        resource "aws_lb" "alb" {}
        """
        (self.workspace / "main.tf").write_text(main_tf, encoding="utf-8")
        report = self.reconciler.reconcile(
            workspace_dir=self.workspace,
            architecture_json={"cloud_provider": "aws"},
            cloud_provider="aws",
        )
        self.assertLess(report.overall_score, 75)
        self.assertEqual(report.status, "BLOCKED ✗")
    def test_azure_hub_spoke_reconciler_100_percent(self):
        main_tf = """
        resource "azurerm_virtual_network" "hub" {}
        resource "azurerm_virtual_network" "spoke1" {}
        resource "azurerm_virtual_network" "spoke2" {}
        resource "azurerm_virtual_network" "spoke3" {}
        resource "azurerm_virtual_network" "spoke4" {}

        resource "azurerm_subnet" "sub_bastion" {}
        resource "azurerm_subnet" "sub_fw" {}
        resource "azurerm_subnet" "sub_gw" {}
        resource "azurerm_subnet" "sub_spoke1" {}
        resource "azurerm_subnet" "sub_spoke2" {}

        resource "azurerm_virtual_network_peering" "hub_to_spoke1" { allow_gateway_transit = true }
        resource "azurerm_virtual_network_peering" "spoke1_to_hub" { use_remote_gateways = true }

        resource "azurerm_public_ip" "fw_pip" { sku = "Standard" }
        resource "azurerm_public_ip" "bastion_pip" { sku = "Standard" }

        resource "azurerm_firewall" "fw" {}
        resource "azurerm_bastion_host" "bastion" {}
        resource "azurerm_virtual_network_gateway" "vpn" {}

        resource "azurerm_network_security_group" "nsg_spoke1" {}
        resource "azurerm_subnet_network_security_group_association" "nsg_assoc1" {}
        resource "azurerm_subnet_network_security_group_association" "nsg_assoc2" {}

        resource "azurerm_route_table" "spoke_rt" {}
        resource "azurerm_subnet_route_table_association" "udr_assoc1" {}
        resource "azurerm_subnet_route_table_association" "udr_assoc2" {}

        resource "azurerm_linux_virtual_machine" "vm" {}
        """
        (self.workspace / "main.tf").write_text(main_tf, encoding="utf-8")
        report = self.reconciler.reconcile(
            workspace_dir=self.workspace,
            architecture_json={"cloud_provider": "azure"},
            cloud_provider="azure",
        )
        self.assertEqual(report.overall_score, 100)
        self.assertEqual(report.status, "APPROVED ✓")
        self.assertEqual(len(report.critical_gaps), 0)


if __name__ == "__main__":
    unittest.main()
