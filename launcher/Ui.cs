using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace ToText
{
    /// <summary>The look of the program (vtekst\theme.py) for the setup window: the same colours, fonts and buttons.</summary>
    static class Ui
    {
        public static bool Dark = !SystemIsLight();
        public static float Scale = 1;

        public static Color Page { get { return Dark ? Hex(0x141415) : Hex(0xfafafa); } }
        public static Color Card { get { return Dark ? Hex(0x19191b) : Hex(0xffffff); } }
        public static Color Raised { get { return Dark ? Hex(0x232325) : Hex(0xe9e9eb); } }
        public static Color RaisedHover { get { return Dark ? Hex(0x2b2b2e) : Hex(0xe1e1e4); } }
        public static Color Text { get { return Dark ? Hex(0xededed) : Hex(0x171717); } }
        public static Color Secondary { get { return Dark ? Hex(0xa1a1a6) : Hex(0x525252); } }
        public static Color Muted { get { return Dark ? Hex(0x85858b) : Hex(0x6b6b6b); } }
        public static Color Line { get { return Dark ? Hex(0x37373a) : Hex(0xd4d4d6); } }
        public static Color Accent { get { return Hex(0xf2c94c); } }
        public static Color AccentHover { get { return Dark ? Hex(0xf5d36b) : Hex(0xeabf3d); } }
        public static Color AccentPressed { get { return Dark ? Hex(0xdbb43a) : Hex(0xd9ae2b); } }
        public static Color OnAccent { get { return Hex(0x171717); } }
        public static Color AccentInk { get { return Dark ? Hex(0xf2c94c) : Hex(0x8a6100); } }
        public static Color Negative { get { return Dark ? Hex(0xe5484d) : Hex(0xc81e1e); } }

        // One collection per file: the first family in it is the font of that file.
        static readonly PrivateFontCollection regular = new PrivateFontCollection(),
            semibold = new PrivateFontCollection(), mono = new PrivateFontCollection();

        [DllImport("gdi32.dll", CharSet = CharSet.Unicode)]
        static extern int AddFontResourceEx(string file, uint flags, IntPtr reserved);
        [DllImport("dwmapi.dll")]
        static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);

        static Color Hex(int rgb)
        {
            return Color.FromArgb(255, (rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255);
        }

        static bool SystemIsLight()
        {
            using (var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(
                @"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"))
            {
                object value = key == null ? null : key.GetValue("AppsUseLightTheme");
                return !(value is int) || (int)value != 0;
            }
        }

        /// <summary>The fonts of the program, for this process only: nothing is installed.</summary>
        public static void Load()
        {
            Add(regular, "IBMPlexSans-Regular.ttf");
            Add(semibold, "IBMPlexSans-SemiBold.ttf");
            Add(mono, "IBMPlexMono-Regular.ttf");
            using (Graphics screen = Graphics.FromHwnd(IntPtr.Zero))
                Scale = screen.DpiX / 96f;
        }

        public static int Px(float value) { return (int)Math.Round(value * Scale); }
        static void Add(PrivateFontCollection fonts, string name)
        {
            if (Folders.Program == null)
                return; // the files of the program are missing, and this window says so
            string file = Path.Combine(Folders.Program, "vtekst", "assets", "fonts", name);
            if (File.Exists(file) && AddFontResourceEx(file, 0x10, IntPtr.Zero) > 0) // FR_PRIVATE: for drawing
                fonts.AddFontFile(file); // for creating a Font, that is a different list
        }

        public static Font Sans(float size, bool bold)
        {
            return bold ? Create(semibold, "Segoe UI Semibold", size) : Create(regular, "Segoe UI", size);
        }

        public static Font Mono(float size) { return Create(mono, "Consolas", size); }

        static Font Create(PrivateFontCollection own, string fallback, float size)
        {
            return own.Families.Length > 0
                ? new Font(own.Families[0], size * Scale, FontStyle.Regular, GraphicsUnit.Pixel)
                : new Font(fallback, size * Scale, FontStyle.Regular, GraphicsUnit.Pixel);
        }

        public static void DarkTitle(Form form)
        {
            int on = Dark ? 1 : 0;
            try
            {
                DwmSetWindowAttribute(form.Handle, 20, ref on, 4);
            }
            catch (DllNotFoundException)
            {
            }
        }

        public static GraphicsPath Round(RectangleF r, float radius)
        {
            var path = new GraphicsPath();
            float d = radius * 2;
            path.AddArc(r.X, r.Y, d, d, 180, 90);
            path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        public static void Box(Graphics g, Rectangle bounds, Color fill, Color line)
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (GraphicsPath path = Round(new RectangleF(bounds.X + .5f, bounds.Y + .5f, bounds.Width - 1.5f, bounds.Height - 1.5f), Px(8)))
            using (var brush = new SolidBrush(fill))
            using (var pen = new Pen(line, Math.Max(1, Px(1))))
            {
                g.FillPath(brush, path);
                g.DrawPath(pen, path);
            }
            g.SmoothingMode = SmoothingMode.Default;
        }

        public const TextFormatFlags Wrap = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding;

        public static int TextHeight(string text, Font font, int width)
        {
            return TextRenderer.MeasureText(text, font, new Size(width, 10000), Wrap).Height;
        }
    }

    sealed class PushButton : Button
    {
        readonly bool primary;
        bool over, down;

        public PushButton(bool primary)
        {
            this.primary = primary;
            Font = Ui.Sans(14, primary);
            Height = Ui.Px(40);
            Cursor = Cursors.Hand;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
        }

        public void FitWidth()
        {
            Width = TextRenderer.MeasureText(Text, Font).Width + Ui.Px(24);
        }

        protected override void OnMouseEnter(EventArgs e) { over = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { over = down = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnMouseDown(MouseEventArgs e) { down = true; Invalidate(); base.OnMouseDown(e); }
        protected override void OnMouseUp(MouseEventArgs e) { down = false; Invalidate(); base.OnMouseUp(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.Clear(Parent.BackColor);
            Color fill = primary ? (down ? Ui.AccentPressed : over ? Ui.AccentHover : Ui.Accent)
                                 : (down ? Ui.RaisedHover : over ? Ui.Raised : Ui.Card);
            Color text = primary ? Ui.OnAccent : Ui.Text, line = primary ? fill : Ui.Line;
            if (!Enabled)
            {
                fill = Ui.Raised;
                text = Ui.Muted;
                line = Ui.Line;
            }
            else if (Focused && ShowFocusCues)
                line = primary ? Ui.Text : Ui.AccentInk;
            Ui.Box(e.Graphics, ClientRectangle, fill, line);
            TextRenderer.DrawText(e.Graphics, Text, Font, ClientRectangle, text,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
        }
    }

    /// <summary>EN and RU in the corner, as in the window of the program.</summary>
    sealed class LanguageButton : Button
    {
        bool current, over;

        public LanguageButton(string text)
        {
            Text = text;
            Font = Ui.Sans(12, false);
            Size = new Size(Ui.Px(30), Ui.Px(26));
            Cursor = Cursors.Hand;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
        }

        public bool Current
        {
            get { return current; }
            set { current = value; Invalidate(); }
        }

        protected override void OnMouseEnter(EventArgs e) { over = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { over = false; Invalidate(); base.OnMouseLeave(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            Color fill = current ? Ui.Raised : Parent.BackColor;
            e.Graphics.Clear(Parent.BackColor);
            Ui.Box(e.Graphics, ClientRectangle, fill, Focused && ShowFocusCues ? Ui.AccentInk : fill);
            TextRenderer.DrawText(e.Graphics, Text, Font, ClientRectangle, current || over ? Ui.Text : Ui.Muted,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding);
        }
    }

    /// <summary>One of the two variants: a card with a title and a line of explanation.</summary>
    sealed class Choice : RadioButton
    {
        public string Title = "", Detail = "";
        readonly Font titleFont = Ui.Sans(14, true), detailFont = Ui.Sans(13, false);

        public Choice()
        {
            Cursor = Cursors.Hand;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
        }

        int TextLeft { get { return Ui.Px(40); } }

        public void Say(string title, string detail)
        {
            Title = title;
            Detail = detail;
            AccessibleName = title + ". " + detail;
            Height = Ui.Px(12) + titleFont.Height + Ui.Px(2) + Ui.TextHeight(detail, detailFont, Width - TextLeft - Ui.Px(16)) + Ui.Px(12);
            Invalidate();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.Clear(Parent.BackColor);
            bool focus = Focused && ShowFocusCues;
            Ui.Box(g, ClientRectangle, Enabled ? Ui.Card : Ui.Page, Checked || focus ? Ui.AccentInk : Ui.Line);

            int size = Ui.Px(16), top = Ui.Px(12) + (titleFont.Height - size) / 2;
            var circle = new Rectangle(Ui.Px(13), top, size, size);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (var pen = new Pen(Checked ? Ui.AccentInk : Ui.Muted, Math.Max(1.4f, 1.4f * Ui.Scale)))
                g.DrawEllipse(pen, circle);
            if (Checked)
                using (var brush = new SolidBrush(Ui.AccentInk))
                    g.FillEllipse(brush, RectangleF.Inflate(circle, -size / 4f, -size / 4f));
            g.SmoothingMode = SmoothingMode.Default;

            int width = Width - TextLeft - Ui.Px(16);
            TextRenderer.DrawText(g, Title, titleFont, new Rectangle(TextLeft, Ui.Px(12), width, titleFont.Height),
                Enabled ? Ui.Text : Ui.Muted, TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding);
            TextRenderer.DrawText(g, Detail, detailFont,
                new Rectangle(TextLeft, Ui.Px(14) + titleFont.Height, width, Height), Enabled ? Ui.Secondary : Ui.Muted, Ui.Wrap);
        }
    }

    sealed class Tick : CheckBox
    {
        public Tick()
        {
            Cursor = Cursors.Hand;
            Font = Ui.Sans(14, false);
            Height = Ui.Px(24);
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.Clear(Parent.BackColor);
            int size = Ui.Px(18);
            var box = new Rectangle(0, (Height - size) / 2, size, size);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (GraphicsPath path = Ui.Round(new RectangleF(box.X + .5f, box.Y + .5f, size - 1.5f, size - 1.5f), Ui.Px(4)))
            using (var fill = new SolidBrush(Checked ? Ui.Accent : Ui.Card))
            using (var pen = new Pen(Checked ? Ui.Accent : Focused && ShowFocusCues ? Ui.AccentInk : Ui.Muted, Math.Max(1, Ui.Scale)))
            {
                g.FillPath(fill, path);
                g.DrawPath(pen, path);
            }
            if (Checked)
                using (var pen = new Pen(Ui.OnAccent, 2 * Ui.Scale) { StartCap = LineCap.Round, EndCap = LineCap.Round })
                    g.DrawLines(pen, new[]
                    {
                        new PointF(box.X + size * .26f, box.Y + size * .52f), new PointF(box.X + size * .43f, box.Y + size * .69f),
                        new PointF(box.X + size * .75f, box.Y + size * .32f),
                    });
            g.SmoothingMode = SmoothingMode.Default;
            TextRenderer.DrawText(g, Text, Font, new Rectangle(size + Ui.Px(8), 0, Width, Height), Ui.Text,
                TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding);
        }
    }

    sealed class Bar : Control
    {
        double value;

        public Bar()
        {
            Height = Ui.Px(6);
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
        }

        public double Value
        {
            get { return value; }
            set { this.value = Math.Max(0, Math.Min(1, value)); Invalidate(); }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.Clear(Parent.BackColor);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (GraphicsPath track = Ui.Round(new RectangleF(0, 0, Width - 1, Height - 1), (Height - 1) / 2f))
            using (var brush = new SolidBrush(Ui.Raised))
                g.FillPath(brush, track);
            float width = Math.Max(Height, (float)(Width * value));
            using (GraphicsPath done = Ui.Round(new RectangleF(0, 0, width - 1, Height - 1), (Height - 1) / 2f))
            using (var brush = new SolidBrush(Ui.Accent))
                g.FillPath(brush, done);
        }
    }
}
