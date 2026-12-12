using System.Text;
namespace Sims3Coop
{
    public static partial class Coop
    {
        private static string Encode64(byte[] data)
        {
            const string alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
            StringBuilder result = new StringBuilder((data.Length + 2) / 3 * 4);
            for (int i = 0; i < data.Length; i += 3)
            {
                int value = data[i] << 16;
                if (i + 1 < data.Length) value |= data[i + 1] << 8;
                if (i + 2 < data.Length) value |= data[i + 2];
                result.Append(alphabet[(value >> 18) & 63]).Append(alphabet[(value >> 12) & 63]);
                result.Append(i + 1 < data.Length ? alphabet[(value >> 6) & 63] : '=');
                result.Append(i + 2 < data.Length ? alphabet[value & 63] : '=');
            }
            return result.ToString();
        }
    }
}
