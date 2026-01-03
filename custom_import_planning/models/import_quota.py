from odoo import models, fields, api
from odoo.exceptions import ValidationError

class ImportQuota(models.Model):
    _name = 'import.quota'
    _description = 'Master Persetujuan Impor (PI)'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    name = fields.Char('Nomor SK (PI)', required=True, tracking=True)
    
    lbl_button = fields.Char(string="Action", default="KLIK UNTUK PILIH", readonly=True)
    
    partner_id = fields.Many2one('import.partner', string='Importir', 
                                 domain=[('type', '=', 'importir')], 
                                 required=True, tracking=True)
    
    hs_code = fields.Char(string='HS Code (Pos Tarif)', required=True, 
                          help="Format: 8 digit (Misal: 7318.15.00)")
    
    description = fields.Char(string='Uraian Barang (SK)', 
                              help="Deskripsi umum barang sesuai yang tertulis di SK PI")

    product_ids = fields.One2many('import.quota.product', 'quota_id', string='Daftar Produk')

    start_date = fields.Date('Berlaku Mulai', required=True)
    end_date = fields.Date('Berlaku Sampai', required=True)
    
    total_quota = fields.Float('Total Kuota Awal', required=True, tracking=True)
    
    # Store=True agar bisa dicari/filter
    booked_quota = fields.Float('Total Booking (VO)', compute='_compute_remaining', store=True, 
                                help="Total kuota yang diminta via VO.")
    realized_quota = fields.Float('Total Realisasi (LS)', compute='_compute_remaining', store=True, 
                                  help="Total kuota yang sudah direalisasikan via LS (Approved).")
    
    remaining_quota = fields.Float('Sisa Saldo', compute='_compute_remaining', store=True)
    usage_progress = fields.Float('Persentase', compute='_compute_remaining', store=True)
    
    request_line_ids = fields.One2many('import.request.line', 'quota_id', string='History Penggunaan')
    
    history_count = fields.Integer(compute='_compute_history_count')

    evidence_file = fields.Binary(string='Bukti Fisik SK', attachment=True)
    evidence_filename = fields.Char(string='Nama File')
    is_active_quota = fields.Boolean(string='Status Aktif', compute='_compute_active_status')

    # =========================================================
    # LOGIC COMPUTE YANG DIPERBAIKI (LEBIH TELITI)
    # =========================================================

    def _compute_history_count(self):
        for rec in self:
            rec.history_count = len(rec.request_line_ids)

    # Dependency UPDATE: Pantau perubahan status LS dan flag Last LS
    @api.depends('total_quota', 
                 'request_line_ids.qty_ceisa', 
                 'request_line_ids.request_id.state', 
                 'request_line_ids.ls_line_ids.qty_realization', 
                 'request_line_ids.ls_line_ids.ls_id.state',      # Penting: Pantau Status LS
                 'request_line_ids.request_id.ls_ids.is_last_ls', # Penting: Pantau Flag Last LS
                 'request_line_ids.request_id.ls_ids.state')      # Penting: Pantau Status Header LS
    def _compute_remaining(self):
        for rec in self:
            total_booked = 0.0
            total_realized = 0.0
            calculator_usage = 0.0 

            # 1. Tentukan Status Valid
            # VO dianggap valid jika statusnya:
            vo_valid_states = ['submitted', 'in_progress', 'checked', 'submission', 'approved']
            
            # [PERBAIKAN] LS dianggap valid jika 'approved' ATAU 'done'
            # Karena LS yang sudah Generate Job statusnya berubah jadi 'done'
            ls_valid_states = ['approved', 'done']

            # 2. Filter VO yang relevan
            valid_vo_lines = rec.request_line_ids.filtered(lambda l: l.request_id.state in vo_valid_states)

            # 3. Iterasi per Dokumen VO (Header Request)
            unique_requests = valid_vo_lines.mapped('request_id')

            for req in unique_requests:
                # Ambil baris VO yang milik quota ini saja
                lines_in_req = valid_vo_lines.filtered(lambda l: l.request_id == req)
                
                # A. HITUNG BOOKING (Qty VO)
                sub_booked = sum(lines_in_req.mapped('qty_ceisa'))
                total_booked += sub_booked

                # B. HITUNG REALISASI (Qty LS Line)
                sub_realized = 0.0
                for vo_line in lines_in_req:
                    # Ambil anak LS Line yang status induknya Valid (Approved/Done)
                    valid_ls_children = vo_line.ls_line_ids.filtered(lambda child: child.ls_id.state in ls_valid_states)
                    sub_realized += sum(valid_ls_children.mapped('qty_realization'))
                
                total_realized += sub_realized

                # C. LOGIC SWITCHING (LAST LS)
                # Cek apakah di VO ini ada LS yang dicentang 'Last LS' DAN statusnya Valid
                has_final_ls = req.ls_ids.filtered(lambda l: l.is_last_ls and l.state in ls_valid_states)

                if has_final_ls:
                    # KASUS FINAL: Gunakan angka Realisasi (meskipun 0, misal batal impor)
                    calculator_usage += sub_realized
                else:
                    # KASUS JALAN: Gunakan angka Booking
                    calculator_usage += sub_booked

            # 4. Set Nilai Akhir
            rec.booked_quota = total_booked
            rec.realized_quota = total_realized
            
            # Sisa = Total Awal - Penggunaan (hasil switching tadi)
            rec.remaining_quota = rec.total_quota - calculator_usage
            
            # Progress Bar
            if rec.total_quota > 0:
                rec.usage_progress = (calculator_usage / rec.total_quota) * 100
            else:
                rec.usage_progress = 0.0

    @api.depends('start_date', 'end_date', 'evidence_file', 'remaining_quota')
    def _compute_active_status(self):
        for rec in self:
            today = fields.Date.context_today(rec)
            has_file = bool(rec.evidence_file)
            in_date_range = False
            if rec.start_date and rec.end_date:
                in_date_range = rec.start_date <= today <= rec.end_date
            has_quota = rec.remaining_quota > 0
            rec.is_active_quota = has_file and in_date_range and has_quota

    # =========================================================
    # ONCHANGE & HELPER
    # =========================================================

    @api.onchange('hs_code')
    def _onchange_hs_code_populate(self):
        if self.hs_code:
            matching_products = self.env['import.product'].search([('hs_code', '=', self.hs_code)])
            lines = []
            for prod in matching_products:
                lines.append((0, 0, {
                    'product_id': prod.id,
                    'is_excluded': False 
                }))
            self.product_ids = [(5, 0, 0)] + lines

    def action_refresh_products(self):
        self._onchange_hs_code_populate()

    # =========================================================
    # ACTIONS
    # =========================================================

    def action_view_usage_history(self):
        self.ensure_one()
        tree_view_id = self.env.ref('custom_import_planning.view_quota_history_line_tree').id
        
        return {
            'name': 'History Penggunaan Kuota',
            'type': 'ir.actions.act_window',
            'res_model': 'import.request.line',
            'view_mode': 'tree,form',
            'views': [(tree_view_id, 'tree'), (False, 'form')], 
            'domain': [('quota_id', '=', self.id)],
            'context': {
                'create': False, 
                'edit': False,
                'search_default_group_by_req': 1 
            },
        }

    def action_select_this_quota(self):
        self.ensure_one()
        line_id = self.env.context.get('active_line_id')

        if not line_id:
            return {'type': 'ir.actions.act_window_close'}

        line = self.env['import.request.line'].browse(line_id)
        line.write({'quota_id': self.id})

        if not line.request_id.partner_id:
            line.request_id.write({'partner_id': self.partner_id.id})
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': 'Importir Terkunci',
                    'message': f"Dokumen otomatis diset untuk: {self.partner_id.name}",
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.act_window_close'}
                }
            }
        return {'type': 'ir.actions.act_window_close'}

    def action_force_recompute(self):
        """
        Action ini dipanggil dari Menu Action (Server Action)
        untuk memaksa hitung ulang field compute yang store=True.
        """
        # self berisi record yang dicentang oleh user
        self._compute_remaining()
        self._compute_active_status()
        
        # Opsional: Kirim notifikasi sukses ke user
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Recompute Selesai',
                'message': f'{len(self)} data kuota berhasil dihitung ulang.',
                'type': 'success',
                'sticky': False,
            }
        }

class ImportQuotaProduct(models.Model):
    _name = 'import.quota.product'
    _description = 'Detail Produk pada Kuota'

    quota_id = fields.Many2one('import.quota', string='Quota Ref', ondelete='cascade')
    product_id = fields.Many2one('import.product', string='Produk', required=True)
    product_hs_code = fields.Char(related='product_id.hs_code', string='HS (Produk)', readonly=True)
    is_excluded = fields.Boolean(string='Exclude?', default=False, 
                                 help="Centang jika produk ini DILARANG menggunakan kuota ini.")