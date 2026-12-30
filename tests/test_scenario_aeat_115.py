import datetime
import unittest
from decimal import Decimal
from unittest.mock import patch

from stdnum import get_cc_module
from proteus import Model, Wizard
from trytond.modules.account.tests.tools import create_fiscalyear
from trytond.modules.account_invoice.tests.tools import \
    set_fiscalyear_invoice_sequences
from trytond.modules.company.tests.tools import create_company, get_company
from trytond.modules.currency.tests.tools import get_currency
from trytond.tests.test_tryton import drop_db
from trytond.tests.tools import activate_modules


class Test(unittest.TestCase):

    def setUp(self):
        self.vies_patcher = patch.object(
            get_cc_module('eu', 'vat'), 'check_vies',
            return_value={
                'valid': True,
                'name': 'Test Party',
                'address': 'Test Address',
                })
        self.vies_patcher.start()
        drop_db()
        super().setUp()

    def tearDown(self):
        self.vies_patcher.stop()
        drop_db()
        super().tearDown()

    def test(self):

        today = datetime.date.today()

        # account_es looks up Spain and its subdivisions during activation.
        config = activate_modules('country')
        Country = Model.get('country.country')
        spain = Country(name='Spain', code='ES', code3='ESP')
        spain.subdivisions.new(name='Ceuta', code='ES-CE')
        spain.subdivisions.new(name='Melilla', code='ES-ML')
        spain.subdivisions.new(name='Canarias', code='ES-CN')
        spain.save()

        Module = Model.get('ir.module')
        modules = ['aeat_115', 'account_es', 'account_invoice']
        records = Module.find([('name', 'in', modules)])
        self.assertCountEqual([record.name for record in records], modules)
        Module.click(records, 'activate')
        Wizard('ir.module.activate_upgrade').execute('upgrade')
        Model.reset(config)

        # Create company
        eur = get_currency('EUR')
        _ = create_company(currency=eur)
        company = get_company()
        tax_identifier = company.party.identifiers.new()
        tax_identifier.type = 'eu_vat'
        tax_identifier.code = 'ESB01000009'
        company.party.save()

        # Create fiscal year
        fiscalyear = set_fiscalyear_invoice_sequences(
            create_fiscalyear(company))
        fiscalyear.click('create_period')

        # Create chart of accounts
        AccountTemplate = Model.get('account.account.template')
        Account = Model.get('account.account')
        account_template, = AccountTemplate.find([('parent', '=', None),
                                                  ('name', 'ilike',
                                                   'Plan General Contable%')])
        create_chart = Wizard('account.create_chart')
        create_chart.execute('account')
        create_chart.form.account_template = account_template
        create_chart.form.company = company
        create_chart.execute('create_account')
        receivable, = Account.find([
            ('type.receivable', '=', True),
            ('code', '=', '4300'),
            ('company', '=', company.id),
        ],
                                   limit=1)
        payable, = Account.find([
            ('type.payable', '=', True),
            ('code', '=', '4100'),
            ('company', '=', company.id),
        ],
                                limit=1)
        revenue, = Account.find([
            ('type.revenue', '=', True),
            ('code', '=', '7000'),
            ('company', '=', company.id),
        ],
                                limit=1)
        expense, = Account.find([
            ('type.expense', '=', True),
            ('code', '=', '600'),
            ('company', '=', company.id),
        ],
                                limit=1)
        create_chart.form.account_receivable = receivable
        create_chart.form.account_payable = payable
        create_chart.execute('create_properties')

        # Get Rent Tax rule
        TaxRule = Model.get('account.tax.rule')
        tax_rule, = TaxRule.find([
            ('company', '=', company.id),
            ('kind', '=', 'purchase'),
            ('name', '=', 'Retención IRPF Arrendamientos 19%'),
        ])

        # Create parties
        Party = Model.get('party.party')
        supplier01 = Party(name='Supplier01')
        supplier01.supplier_tax_rule = tax_rule
        identifier = supplier01.identifiers.new()
        identifier.type = 'eu_vat'
        identifier.code = 'ES00000000T'
        supplier01.save()
        supplier02 = Party(name='Supplier02')
        supplier02.supplier_tax_rule = tax_rule
        identifier = supplier02.identifiers.new()
        identifier.type = 'eu_vat'
        identifier.code = 'ES00000001R'
        supplier02.save()

        # Create account category
        Tax = Model.get('account.tax')
        ModelData = Model.get('ir.model.data')
        template_id = ModelData.get_id('account_es', 'iva_sop_21_ser',
            config.context)
        tax, = Tax.find([
            ('company', '=', company.id),
            ('template', '=', template_id),
            ])
        ProductCategory = Model.get('product.category')
        account_category = ProductCategory(name="Account Category")
        account_category.accounting = True
        account_category.account_expense = expense
        account_category.account_revenue = revenue
        account_category.supplier_taxes.append(tax)
        account_category.save()

        # Create product
        ProductUom = Model.get('product.uom')
        unit, = ProductUom.find([('name', '=', 'Unit')])
        ProductTemplate = Model.get('product.template')
        template = ProductTemplate()
        template.name = 'product'
        template.default_uom = unit
        template.type = 'service'
        template.list_price = Decimal('40')
        template.account_category = account_category
        product, = template.products
        product.cost_price = Decimal('25')
        template.save()
        product, = template.products

        # Create invoices
        Invoice = Model.get('account.invoice')
        invoice = Invoice()
        invoice.type = 'in'
        invoice.party = supplier01
        invoice.invoice_date = today
        line = invoice.lines.new()
        line.product = product
        line.quantity = 1
        line.unit_price = Decimal('700')
        invoice.click('post')
        self.assertEqual(invoice.state, 'posted')
        self.assertEqual(invoice.total_amount, Decimal('714.00'))
        Invoice = Model.get('account.invoice')
        invoice = Invoice()
        invoice.type = 'in'
        invoice.party = supplier02
        invoice.invoice_date = today
        line = invoice.lines.new()
        line.product = product
        line.quantity = 1
        line.unit_price = Decimal('500')
        invoice.click('post')
        self.assertEqual(invoice.state, 'posted')
        self.assertEqual(invoice.total_amount, Decimal('510.00'))

        # Generate AEAT 115 Report
        Report = Model.get('aeat.115.report')
        report = Report()
        report.year = today.year
        report.type = 'I'
        report.period = "%02d" % (today.month)
        report.company_vat = 'ESB01000009'
        report.click('calculate')
        self.assertEqual(report.parties, 2)
        self.assertEqual(report.withholdings_payments_amount, Decimal('228.00'))

        # Test report is generated correctly
        report.file_
        report.click('process')
        self.assertEqual(bool(report.file_), True)
