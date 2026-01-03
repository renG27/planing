from odoo import models, fields, api, _

def unique_list(seq):
    seen = set()
    return [x for x in seq if not (x in seen or seen.add(x))]

class ImportRequestLine(models.Model):
    _name = 'import.request.line'
    _description = 'Detail Barang Request (Multi-Line)'
    _order = 'sequence, id'

    request_id = fields.Many2one('import.request', string='Request Ref', required=True, ondelete='cascade')
    sequence = fields.Integer(string='Sequence', default=10)

    # [FIELD CERMIN]
    partner_id = fields.Many2one(related='request_id.partner_id', string='Importir', store=True, readonly=True)

    # =========================================================
    # KELOMPOK 1: IDENTITAS
    # =========================================================
    product_id = fields.Many2one('import.product', string='Produk', required=True)
    
    hs_code = fields.Char(string='HS Code', store=True) 
    description = fields.Char(string='Uraian Barang (BL)', store=True)
    brand = fields.Char(string='Merk/Brand', store=True)
    origin_country_id = fields.Many2one('res.country', string='Negara Asal')

    # =========================================================
    # ZONA 1: DATA INVOICE
    # =========================================================
    qty_invoice = fields.Float('Qty Invoice', required=True, default=1.0)
    uom_invoice_id = fields.Many2one('import.reference', string='Satuan Invoice', 
                                     domain=[('category', '=', 'uom')])
    price_unit = fields.Float('Harga Satuan')
    # =========================================================
    # ZONA 2: KONVERSI (LIBRARY)
    # =========================================================
    # Link ke Master (Hasil Pilihan Pop-up)
    conversion_id = fields.Many2one('import.product.conversion', string='Standar Konversi', 
                                    readonly=True, 
                                    domain="[('product_id', '=', product_id)]")
    
    # [FIX] Rename manual_factor -> conversion_value (Agar sesuai XML & Tombol)
    # Field ini menampung angka faktor, baik dari Master ataupun Manual.
    conversion_value = fields.Float('Faktor Konversi', default=1.0, digits=(12, 4), required=True)

    # Bukti Upload (Pindah ke Sini)
    evidence_file = fields.Binary('Bukti Konversi', attachment=True)
    evidence_name = fields.Char('Nama File')

    # =========================================================
    # ZONA 3: DATA CEISA & FISIK
    # =========================================================
    qty_ceisa = fields.Float('Qty Ceisa (Lapor)', compute='_compute_ceisa_values', 
                             store=True, readonly=False,
                             help="Angka ini yang akan memotong Saldo Kuota")
    
    uom_ceisa_id = fields.Many2one('import.reference', string='Satuan Ceisa', 
                                   domain=[('category', '=', 'uom')])

    netto = fields.Float('Netto (Kg)', required=True, default=0.0)
    bruto = fields.Float('Bruto (Kg)', default=0.0)
    volume = fields.Float('Volume (m3)', default=0.0)

    # =========================================================
    # KELOMPOK 4: VALIDASI KUOTA
    # =========================================================
    quota_id = fields.Many2one('import.quota', string='Gunakan Kuota PI', readonly=True)
    quota_sisa = fields.Float(related='quota_id.remaining_quota', string='Sisa Saldo', readonly=True)
    
    quota_status = fields.Selection([
        ('ok', 'Aman'),
        ('warning', 'Hampir Habis'),
        ('over', 'Tidak Cukup'),
        ('skip', 'Non-Lartas')
    ], string='Status', compute='_compute_quota_status', store=True)
    parent_state = fields.Selection(related='request_id.state', string='Status VO', store=True)
    ls_line_ids = fields.One2many('import.request.ls.line', 'request_line_id', string='Related LS Lines')
    ls_names = fields.Char(string='No. LS', compute='_compute_ls_info', store=True)
    qty_realized_accumulated = fields.Float(string='Qty Realization', compute='_compute_ls_info',store=True)

    # =========================================================
    # LOGIC FUNCTIONS
    # =========================================================
   # 3. Update Dependency menggunakan relasi One2many
    @api.depends('ls_line_ids.qty_realization', 'ls_line_ids.ls_id.state', 'ls_line_ids.ls_id.name')
    def _compute_ls_info(self):
        for rec in self:
            # Ambil LS Line yang valid (Status LS bukan rejected/cancel)
            valid_lines = rec.ls_line_ids.filtered(lambda l: l.ls_id.state != 'rejected')
            
            # A. Gabung Nama LS
            names = valid_lines.mapped('ls_id.name')
            rec.ls_names = ", ".join(unique_list(names)) if names else "-"
            
            # B. Total Realisasi
            # Karena store=True, angka ini disimpan di DB dan bisa di-SUM oleh Group By Odoo
            rec.qty_realized_accumulated = sum(valid_lines.mapped('qty_realization'))

    @api.onchange('product_id')
    def _onchange_product_defaults(self):
        """
        Saat pilih produk: 
        1. Isi Identitas Barang (HS Code, dll).
        2. Cari HISTORY pemakaian terakhir produk ini, lalu copy konversinya.
        """
        if self.product_id:
            # A. Isi Identitas Standar
            self.hs_code = self.product_id.hs_code
            self.description = self.product_id.name
            self.brand = self.product_id.brand
            self.uom_invoice_id = self.product_id.uom_id
            
            # Reset dulu
            self.quota_id = False

            # B. LOGIC "LAST USED" (Pemakaian Terakhir)
            # Cari di tabel ini sendiri (import.request.line), filter by Product, urutkan ID terbesar (Terbaru)
            last_used_line = self.env['import.request.line'].search([
                ('product_id', '=', self.product_id.id),
                ('uom_ceisa_id', '!=', False) # Pastikan history tsb valid (punya satuan konversi)
            ], order='id desc', limit=1)

            if last_used_line:
                # KETEMU! Pakai settingan terakhir
                self.conversion_id = last_used_line.conversion_id.id
                self.conversion_value = last_used_line.conversion_value
                self.uom_ceisa_id = last_used_line.uom_ceisa_id.id
                
                # Opsional: Beri notifikasi kecil di log/print (buat debug)
                # print(f"Auto-fill konversi dari history ID: {last_used_line.id}")
            
            else:
                # TIDAK KETEMU (Produk Baru / Belum pernah dipakai)
                # Reset ke default 1.0
                self.conversion_id = False
                self.conversion_value = 1.0
                self.uom_ceisa_id = False
                
    @api.onchange('conversion_id')
    def _onchange_conversion_id(self):
        """Jika user pilih master via dropdown (bukan pop-up), update nilai juga"""
        if self.conversion_id:
            self.conversion_value = self.conversion_id.factor
            self.uom_ceisa_id = self.conversion_id.uom_ceisa_id

    @api.depends('qty_invoice', 'conversion_value')
    def _compute_ceisa_values(self):
        """Logic sederhana: Qty Invoice * Faktor (conversion_value)"""
        for rec in self:
            rec.qty_ceisa = rec.qty_invoice * rec.conversion_value
            
            # Auto-fill Netto jika satuannya KG
            if rec.uom_ceisa_id.code in ['KGM', 'KG']:
                rec.netto = rec.qty_ceisa

    @api.depends('qty_ceisa', 'quota_id', 'quota_sisa')
    def _compute_quota_status(self):
        for rec in self:
            if not rec.quota_id:
                rec.quota_status = 'skip'
            elif rec.qty_ceisa > rec.quota_sisa:
                rec.quota_status = 'over'
            elif rec.quota_sisa < (rec.qty_ceisa * 1.1): 
                rec.quota_status = 'warning'
            else:
                rec.quota_status = 'ok'

    # =========================================================
    # ACTION BUTTONS
    # =========================================================
    
    def action_search_conversion(self):
        """Membuka Pop-up Master Konversi"""
        self.ensure_one()
        return {
            'name': 'Pilih Standar Konversi',
            'type': 'ir.actions.act_window',
            'res_model': 'import.product.conversion',
            'view_mode': 'tree',
            'views': [(self.env.ref('custom_import_planning.view_conversion_popup_tree').id, 'tree')],
            'target': 'new',
            'context': {'active_id': self.id, 'active_model': 'import.request.line'}
        }

    def action_search_quota(self):
        """Membuka Pop-up Kuota"""
        self.ensure_one() 
        
        domain = [('hs_code', '=', self.hs_code), ('remaining_quota', '>', 0)]
        if self.request_id.partner_id:
            domain.append(('partner_id', '=', self.request_id.partner_id.id))
        
        view_id = self.env.ref('custom_import_planning.view_import_quota_popup_tree').id
        
        return {
            'name': f'Pilih Kuota (HS: {self.hs_code or "?"})',
            'type': 'ir.actions.act_window',
            'res_model': 'import.quota',
            'view_mode': 'tree',
            'views': [(view_id, 'tree')],
            'target': 'new',
            'domain': domain,
            'context': {
                'active_line_id': self.id, 
                'default_line_id': self.id
            } 
        }