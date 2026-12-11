using System;
using System.Text;

namespace Sims3Coop
{
    public static partial class Coop
    {
        private const int BulkCapacity = 8 * 1024 * 1024;
        public static readonly byte[] ExportFrame = new byte[64 + BulkCapacity];
        public static readonly byte[] ImportFrame = new byte[64 + BulkCapacity];
        private static uint sBulkSequence;

        private static void ResetBulk()
        {
            InitBulk(ExportFrame, "S3COOP_OUT_730F134B9C2D4B359181A");
            InitBulk(ImportFrame, "S3COOP_IN__730F134B9C2D4B359181A");
            sBulkSequence = 0;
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

        private static string PublishBulk(string text)
        {
            byte[] data = Encoding.UTF8.GetBytes(text);
            if (data.Length > BulkCapacity) throw new InvalidOperationException("Bulk capture exceeds capacity");
            sBulkSequence = unchecked(sBulkSequence + 2); if (sBulkSequence == 0) sBulkSequence = 2;
            BulkInt(ExportFrame, 40, unchecked((int)(sBulkSequence - 1)));
            BulkInt(ExportFrame, 44, data.Length);
            Buffer.BlockCopy(data, 0, ExportFrame, 64, data.Length);
            BulkInt(ExportFrame, 40, unchecked((int)sBulkSequence));
            return sBulkSequence.ToString(Inv);
        }

        private static string ReadBulk(uint expected)
        {
            uint before = BitConverter.ToUInt32(ImportFrame, 40);
            int length = BitConverter.ToInt32(ImportFrame, 44);
            if (before == 0 || (before & 1) != 0 || before != expected || length < 0 || length > BulkCapacity || BitConverter.ToInt64(ImportFrame, 48) != sEpoch)
                throw new InvalidOperationException("Incomplete, stale or oversized bulk input");
            byte[] copy = new byte[length]; Buffer.BlockCopy(ImportFrame, 64, copy, 0, length);
            if (BitConverter.ToUInt32(ImportFrame, 40) != before || BitConverter.ToInt32(ImportFrame, 44) != length)
                throw new InvalidOperationException("Bulk input changed during read");
            return Encoding.UTF8.GetString(copy);
        }
    }
}
