from odoo import models, fields, api, _

class ImportProductConversion(models.Model):
    _name = 'import.product.conversion'
    _description = 'Master Standar Konversi'
    # === [FIX: TAMBAHKAN INHERIT INI] ===
    # Ini wajib ada supaya <div class="oe_chatter"> di XML bisa jalan
    _inherit = ['mail.thread', 'mail.activity.mixin'] 
    
    _rec_name = 'name'
    
    # Nama otomatis: "Roll -> Meter (x200)"
    name = fields.Char(string='Nama Standar', compute='_compute_name', store=True)
    
    # Data Rumus
    uom_invoice_id = fields.Many2one('import.reference', string='Satuan Awal (Invoice)', 
                                     domain=[('category', '=', 'uom')], required=True, tracking=True)
    
    uom_ceisa_id = fields.Many2one('import.reference', string='Satuan Akhir (Ceisa)', 
                                   domain=[('category', '=', 'uom')], required=True, tracking=True)
    
    factor = fields.Float('Faktor Kali', required=True, default=1.0, tracking=True,
                          help="Rumus: Qty Invoice x Faktor = Qty Ceisa")
    
    note = fields.Char('Keterangan', tracking=True)

    @api.depends('uom_invoice_id', 'uom_ceisa_id', 'factor')
    def _compute_name(self):
        for rec in self:
            if rec.uom_invoice_id and rec.uom_ceisa_id:
                # Contoh Output: Roll -> Meter (x200.0)
                rec.name = f"{rec.uom_invoice_id.name} -> {rec.uom_ceisa_id.name} (x{rec.factor})"
            else:
                rec.name = "New Conversion"

    # === TOMBOL MAGIC 'PILIH' (Di dalam Pop-up) ===
    def action_select_this_conversion(self):
        """
        Saat tombol ini diklik di Pop-up, data rumus ini akan ditembakkan
        kembali ke Baris VO (Line) yang sedang aktif.
        """
        # Ambil ID Line yang sedang diedit (dikirim via context)
        line_id = self.env.context.get('active_id')
        active_model = self.env.context.get('active_model')

        if line_id and active_model == 'import.request.line':
            line = self.env['import.request.line'].browse(line_id)
            
            # Tulis data ke Line
            line.write({
                'conversion_id': self.id,           # Link ke Master
                'uom_invoice_id': self.uom_invoice_id.id,
                'uom_ceisa_id': self.uom_ceisa_id.id,
                'conversion_value': self.factor,    # Isi Faktor
                # Qty Ceisa akan otomatis terhitung oleh compute di Line
            })
            
        # Tutup Pop-up
        return {'type': 'ir.actions.act_window_close'}