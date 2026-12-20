using System;
using System.Text;

namespace Sims3Coop
{
    public static partial class Coop
    {
        private const int BulkCapacity = 8 * 1024 * 1024;
        private const int BlockSize = 64 * 1024;
        private static byte[][] OutBlocks, InBlocks;
        public static byte[] ExportFrame, ImportFrame;
        private static uint sBulkSequence;

        private static void ReleaseBulk()
        {
            if (OutBlocks != null)
                for (int i = 0; i < OutBlocks.Length; i++)
                {
                    Array.Clear(OutBlocks[i], 0, 64);
                    Array.Clear(InBlocks[i], 0, 64);
                }
            OutBlocks = InBlocks = null;
            if (ExportFrame != null) Array.Clear(ExportFrame, 0, 64);
            if (ImportFrame != null) Array.Clear(ImportFrame, 0, 64);
            ExportFrame = ImportFrame = null;
            sBulkSequence = 0;
        }

        private static void PrepareBlocks()
        {
            if (ExportFrame != null) return;
            int count = BulkCapacity / BlockSize;
            byte[][] outputs = new byte[count][], inputs = new byte[count][];
            try
            {
                for (int i = 0; i < count; i++)
                {
                    outputs[i] = new byte[64 + BlockSize];
                    inputs[i] = new byte[64 + BlockSize];
                }
            }
            catch (OutOfMemoryException) { return; }
            for (int i = 0; i < count; i++)
            {
                InitBulk(outputs[i], "S3COOP_OUT_730F134B9C2D4B359181A");
                InitBulk(inputs[i], "S3COOP_IN__730F134B9C2D4B359181A");
                BulkInt(outputs[i], 32, 2); BulkInt(inputs[i], 32, 2);
                BulkInt(outputs[i], 60, i); BulkInt(inputs[i], 60, i);
            }
            OutBlocks = outputs; InBlocks = inputs;
            ExportFrame = outputs[0]; ImportFrame = inputs[0];
        }

        private static void FrameHeartbeat()
        {
            if (OutBlocks == null)
            {
                BulkInt(ExportFrame, 56, sTick);
                BulkInt(ImportFrame, 56, sTick);
                return;
            }
            byte[] tick = BitConverter.GetBytes(sTick);
            for (int i = 0; i < OutBlocks.Length; i++)
            {
                Buffer.BlockCopy(tick, 0, OutBlocks[i], 56, 4);
                Buffer.BlockCopy(tick, 0, InBlocks[i], 56, 4);
            }
        }

        private static void PrepareBulk()
        {
            if (ExportFrame != null) return;
            // Nothing large is allocated at menu or world load. Publish only a
            // complete pair. The small paged mailbox remains available on failure.
            byte[] output, input;
            try
            {
                output = new byte[64 + BulkCapacity];
                input = new byte[64 + BulkCapacity];
            }
            catch (OutOfMemoryException) { return; }
            InitBulk(output, "S3COOP_OUT_730F134B9C2D4B359181A");
            InitBulk(input, "S3COOP_IN__730F134B9C2D4B359181A");
            ExportFrame = output;
            ImportFrame = input;
        }

        private static void InitBulk(byte[] buffer, string magic)
        {
            Array.Clear(buffer, 0, 64);
            byte[] marker = Encoding.UTF8.GetBytes(magic);
            Buffer.BlockCopy(marker, 0, buffer, 0, marker.Length);
            BulkInt(buffer, 32, 1); BulkInt(buffer, 36, BulkCapacity);
            Buffer.BlockCopy(BitConverter.GetBytes(sEpoch), 0, buffer, 48, 8);
        }

        private static void BulkInt(byte[] buffer, int offset, int value)
        { Buffer.BlockCopy(BitConverter.GetBytes(value), 0, buffer, offset, 4); }

        private static int sExportBytes;
        private static void BeginBulk()
        {
            if (ExportFrame == null) throw new InvalidOperationException("Bulk transfer not initialized");
            sBulkSequence = unchecked(sBulkSequence + 2); if (sBulkSequence == 0) sBulkSequence = 2;
            BulkInt(ExportFrame, 40, unchecked((int)(sBulkSequence - 1)));
            sExportBytes = 0;
        }

        private static void AppendBulk(string text)
        {
            int length = Encoding.UTF8.GetByteCount(text);
            if (length > BulkCapacity - sExportBytes) throw new InvalidOperationException("Bulk capture exceeds capacity");
            if (OutBlocks == null) Encoding.UTF8.GetBytes(text, 0, text.Length, ExportFrame, 64 + sExportBytes);
            else
            {
                int written = sExportBytes;
                for (int start = 0; start < text.Length; )
                {
                    int n = Math.Min(8192, text.Length - start);
                    if (start + n < text.Length && Char.IsHighSurrogate(text[start+n-1])) n--;
                    byte[] data = Encoding.UTF8.GetBytes(text.Substring(start, n));
                    for (int at = 0; at < data.Length; )
                    {
                        int size = Math.Min(data.Length - at, BlockSize - written % BlockSize);
                        Buffer.BlockCopy(data, at, OutBlocks[written / BlockSize], 64 + written % BlockSize, size);
                        written += size; at += size;
                    }
                    start += n;
                }
                if (written != sExportBytes + length) throw new InvalidOperationException("Incomplete block encoding");
            }
            sExportBytes += length;
        }

        private static string EndBulk()
        {
            BulkInt(ExportFrame, 44, sExportBytes);
            BulkInt(ExportFrame, 40, unchecked((int)sBulkSequence));
            return sBulkSequence.ToString(Inv);
        }

        private static string PublishBulk(string text)
        {
            BeginBulk();
            AppendBulk(text);
            return EndBulk();
        }

        private static string ReadBulk(uint expected)
        {
            if (ImportFrame == null) throw new InvalidOperationException("Bulk transfer not initialized");
            uint before = BitConverter.ToUInt32(ImportFrame, 40);
            int length = BitConverter.ToInt32(ImportFrame, 44);
            if (before == 0 || (before & 1) != 0 || before != expected || length < 0 || length > BulkCapacity || BitConverter.ToInt64(ImportFrame, 48) != sEpoch)
                throw new InvalidOperationException("Incomplete, stale or oversized bulk input");
            string text;
            if (InBlocks == null) text = Encoding.UTF8.GetString(ImportFrame, 64, length);
            else
            {
                // Frame and binding tables are ASCII with base64 text fields.
                StringBuilder parts = new StringBuilder(length);
                for (int at = 0; at < length; at += BlockSize)
                    parts.Append(Encoding.UTF8.GetString(InBlocks[at / BlockSize], 64, Math.Min(BlockSize, length - at)));
                text = parts.ToString();
            }
            if (BitConverter.ToUInt32(ImportFrame, 40) != before || BitConverter.ToInt32(ImportFrame, 44) != length)
                throw new InvalidOperationException("Bulk input changed during read");
            return text;
        }
    }
}
