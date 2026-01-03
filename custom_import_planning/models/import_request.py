from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError

class ImportRequest(models.Model):
    _name = 'import.request'
    _description = 'Import Request (VO)'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc'

    name = fields.Char(string='Nomor Request', required=True, copy=False, readonly=True, index=True, default=lambda self: _('New'))
    
    # === [CUSTOM PARTNER] ===
    partner_id = fields.Many2one('import.partner', string='Importir', 
                                 domain=[('type', '=', 'importir')], 
                                 tracking=True)
    
    supplier_id = fields.Many2one('import.partner', string='Supplier', 
                                  domain=[('type', '=', 'supplier')], 
                                  required=True, tracking=True)
    
    # === [VALUTA] ===
    valuta_id = fields.Many2one('import.reference', string='Mata Uang', 
                                domain=[('category', '=', 'valuta')],
                                required=True)

    # VO Details
    vo_no = fields.Char(string='Nomor VO (KSO)', tracking=True)
    vo_date = fields.Date(string='Tanggal VO', tracking=True)
    
    # Relations
    line_ids = fields.One2many('import.request.line', 'request_id', string='Detail Barang')
    ls_ids = fields.One2many('import.request.ls', 'request_id', string='Laporan Surveyor (LS)')
    doc_ids = fields.One2many('import.request.document', 'request_id', string='Dokumen Pendukung')
    
    # Computes
    total_booking_qty = fields.Float(string='Total Qty', compute='_compute_total_qty', store=True)
    ls_count = fields.Integer(compute='_compute_ls_count')

    has_final_ls = fields.Boolean(compute='_compute_has_final_ls', string='Sudah Final?', store=True)

    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Diajukan (Review)'),
        ('in_progress', 'Validasi Internal'),
        ('checked', 'Siap KSO'),
        ('submission', 'Proses KSO'),
        ('approved', 'VO Terbit'),
        ('revision', 'Revisi'),
        ('rejected', 'Ditolak'),
    ], string='Status', default='draft', tracking=True)

    # Log Sejarah
    log_vo_ids = fields.One2many('import.request.log', 'request_id', string='Log Sejarah')

    # =========================================================
    #  AUTO-GENERATE DOKUMEN
    # =========================================================
    @api.model
    def create(self, vals):
        if vals.get('name', _('New')) == _('New'):
            vals['name'] = self.env['ir.sequence'].next_by_code('import.request') or _('New')
        
        res = super(ImportRequest, self).create(vals)
        res._generate_mandatory_documents()
        return res

    def _generate_mandatory_documents(self):
        """
        Menarik dokumen yang wajib (baik utk Submit maupun Confirm)
        agar user tahu apa saja yang harus disiapkan sejak awal.
        """
        doc_types = self.env['import.reference'].search([
            ('category', '=', 'doc_type'),
            ('required_stage', 'in', ['submit_vo', 'confirm_vo']) 
        ])
        
        for doc_type in doc_types:
            existing = self.doc_ids.filtered(lambda d: d.type_id == doc_type)
            if not existing:
                self.env['import.request.document'].create({
                    'request_id': self.id,
                    'type_id': doc_type.id,
                    'doc_no': False,
                    'doc_date': False
                })

    # =========================================================
    #  VALIDASI KETAT (PER TAHAP)
    # =========================================================
    def check_document_completeness(self, target_stage):
        """
        Validasi dinamis sesuai tahapan yang sedang dijalankan.
        Args:
            target_stage (str): 'submit_vo' atau 'confirm_vo'
        """
        missing_docs = []
        for doc in self.doc_ids:
            # Logic: Jika dokumen ini required_stage-nya SAMA dengan target_stage
            # DAN belum ada file, maka Error.
            if doc.type_id.required_stage == target_stage and not doc.file_upload:
                missing_docs.append(doc.type_id.name)
        
        if missing_docs:
            raise ValidationError(f"Dokumen berikut WAJIB diupload untuk tahap ini:\n- " + "\n- ".join(missing_docs))

    # =========================================================
    #  BUTTON ACTIONS (UPDATED)
    # =========================================================
    
    def action_submit(self):
        if not self.line_ids:
            raise UserError("Mohon isi detail barang terlebih dahulu.")
            
        # [FIX] Cek dokumen yang wajib saat Submit VO saja
        self.check_document_completeness('submit_vo')
        
        self.state = 'submitted'
        self._log_history('submit', 'Dokumen diajukan ke Import Dept.')

    def action_start_review(self):
        self.state = 'in_progress'
        self._log_history('submit', 'Mulai validasi internal.')

    def action_validate_internal(self):
        # [FIX] Cek dokumen yang wajib saat Confirm VO saja
        self.check_document_completeness('confirm_vo')
        
        self.state = 'checked'
        self._log_history('confirm', 'Validasi Internal OK. Siap KSO.')

    def action_submit_kso(self):
        self.state = 'submission'
        self._log_history('submit', 'Dokumen dikirim ke KSO.')

    def action_approve(self):
        """
        [UPDATE] Otomatis ambil Nomor & Tanggal dari Dokumen Pendukung.
        Prioritas: Dokumen yang namanya mengandung 'VO' atau 'KSO' dan memiliki No Dokumen.
        """
        # 1. Cari kandidat dokumen yang sudah diisi Nomor-nya oleh user
        #    Kita cari di dokumen yang tahapannya 'confirm_vo' (Dokumen Final)
        candidates = self.doc_ids.filtered(lambda d: d.doc_no and d.type_id.required_stage == 'confirm_vo')
        
        target_doc = False
        
        # 2. Filter Pintar: Cari yang namanya ada bau-bau 'VO' atau 'KSO'
        #    Biar gak salah ambil nomor Invoice atau Packing List
        for doc in candidates:
            doc_name = doc.type_id.name.upper()
            if 'VO' in doc_name or 'KSO' in doc_name or 'PERSETUJUAN' in doc_name:
                target_doc = doc
                break
        
        # 3. Fallback: Jika tidak ketemu yang spesifik, ambil dokumen confirm pertama yg ada nomornya
        if not target_doc and candidates:
            target_doc = candidates[0]

        # 4. EKSEKUSI SALIN KE HEADER
        if target_doc:
            self.vo_no = target_doc.doc_no
            self.vo_date = target_doc.doc_date or fields.Date.today()

        # 5. Baru Validasi Header (Sekarang header harusnya sudah terisi otomatis)
        if not self.vo_no:
            raise ValidationError(
                "Gagal Approve!\n"
                "Sistem tidak menemukan 'Nomor Dokumen' pada tabel dokumen pendukung (Surat VO/KSO).\n\n"
                "Mohon isi kolom 'No. Dokumen' di baris dokumen VO terlebih dahulu."
            )
        
        # 6. Set Status Approved
        self.state = 'approved'
        
        # [FITUR LOCK OTOMATIS]
        self.doc_ids.write({'is_locked': True})
        
        self._log_history('confirm', f'VO Terbit No: {self.vo_no}. Dokumen dikunci.')

    def action_reject(self):
        self.state = 'rejected'
        self._log_history('reject', 'Pengajuan VO ditolak.')

    def action_ask_revision(self):
        self.state = 'revision'
        self._log_history('reject', 'Dokumen dikembalikan untuk revisi.')

    def action_reset_draft(self):
        self.state = 'draft'
        # Jika reset ke draft, buka kunci dokumen agar bisa diedit lagi
        self.doc_ids.write({'is_locked': False})
        self._log_history('reject', 'Reset manual ke draft.')

    # =========================================================
    #  COMPUTE & HELPER
    # =========================================================
    @api.depends('line_ids.qty_ceisa')
    def _compute_total_qty(self):
        for rec in self:
            rec.total_booking_qty = sum(rec.line_ids.mapped('qty_ceisa'))

    def _compute_ls_count(self):
        for rec in self:
            rec.ls_count = len(rec.ls_ids)
            
    def action_view_ls(self):
        self.ensure_one()
        return {
            'name': 'Laporan Surveyor',
            'type': 'ir.actions.act_window',
            'res_model': 'import.request.ls',
            'view_mode': 'tree,form',
            'domain': [('request_id', '=', self.id)],
            'context': {'default_request_id': self.id}
        }
    
    @api.depends('ls_ids.is_last_ls', 'ls_ids.state')
    def _compute_has_final_ls(self):
        for rec in self:
            # Cek apakah ada anak LS yang dicentang 'is_last_ls' DAN tidak di-reject
            rec.has_final_ls = any(ls.is_last_ls and ls.state != 'rejected' for ls in rec.ls_ids)

    def action_add_extra_ls(self):
        self.ensure_one()
        
        # Validasi ganda (Backend check)
        if not self.has_final_ls:
             raise ValidationError("Tombol ini hanya aktif jika sudah ada LS yang ditandai sebagai 'LS Terakhir'.")

        self._log_history('confirm', 'Membuka form pembuatan LS Susulan.')

        return {
            'name': 'Buat LS Susulan',
            'type': 'ir.actions.act_window',
            'res_model': 'import.request.ls',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_request_id': self.id,
                'default_state': 'draft',
                'default_is_extra': True, # <--- SIGNAL PENTING UTK PITA
            }
        }
    
    def _log_history(self, action_key, note_text):
        self.env['import.request.log'].create({
            'request_id': self.id,
            'type': 'vo',
            'action': action_key,
            'note': note_text,
        })